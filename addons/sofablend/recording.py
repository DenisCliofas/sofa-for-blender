# SPDX-License-Identifier: GPL-3.0-or-later
from contextlib import ExitStack
from math import ceil
from shutil import copyfileobj
from tempfile import TemporaryFile

import bpy
import numpy as np

from . import session, timeline
from .scene_build import mesh_coordinates
from .tool_motion import attach_actions, start_tracks


class MeshTrack:
    attributes = ("point3f[] points", "int[] faceVertexCounts", "int[] faceVertexIndices")

    def __init__(self, obj, index, files, folder):
        self.obj = obj
        self.name = f"Mesh_{index:03d}"
        self.streams = [files.enter_context(TemporaryFile(mode="w+t", encoding="ascii", dir=folder))
                        for _ in self.attributes]
        self.previous_points = None
        self.topology = None

    def sample(self, frame, previous_frame, topology_changed):
        mesh = self.obj.data
        if topology_changed:
            counts = np.empty(len(mesh.polygons), dtype=np.int32)
            indices = np.empty(len(mesh.loops), dtype=np.int32)
            mesh.polygons.foreach_get("loop_total", counts)
            mesh.loops.foreach_get("vertex_index", indices)
            topology = (counts, indices)
            if self.topology is None or any(not np.array_equal(a, b) for a, b in zip(self.topology, topology)):
                if self.previous_points is not None:
                    # Prevent USD from blending across a cut that retains the same vertex count.
                    before_cut = frame - min(0.001, (frame - previous_frame) / 2)
                    self.write_sample(self.streams[0], before_cut, self.previous_points)
                for stream, values in zip(self.streams[1:], topology):
                    self.write_sample(stream, frame, ",".join(map(str, values.tolist())))
                self.topology = topology
        points = ",".join("(%.9g,%.9g,%.9g)" % tuple(point) for point in mesh_coordinates(mesh).tolist())
        self.write_sample(self.streams[0], frame, points)
        self.previous_points = points

    @staticmethod
    def write_sample(stream, frame, values):
        stream.write(f"        {frame:.12g}: [{values}],\n")

    def write_prim(self, output):
        output.write(f'def Mesh "{self.name}" {{\n    uniform token subdivisionScheme = "none"\n')
        for attribute, stream in zip(self.attributes, self.streams):
            output.write(f"    {attribute}.timeSamples = {{\n")
            stream.seek(0)
            copyfileobj(stream, output)
            output.write("    }\n")
        output.write("}\n")


class Recording:
    def __init__(self, solver):
        self.solver = solver
        self.scene = solver.scene
        for body in solver.bodies:
            timeline.validate_cache_target(body.obj)
        self.start = self.scene.frame_current
        self.frame = self.start
        self.fps = self.scene.render.fps / self.scene.render.fps_base
        self.first_step = solver.steps
        self.files = ExitStack()
        self.folder = timeline.cache_folder(self.scene)
        self.path = self.folder / "recording.usda"
        self.committed = False
        self.motion_count = 0
        try:
            self.tracks = [MeshTrack(body.obj, i, self.files, self.folder)
                           for i, body in enumerate(solver.bodies, 1)]
            self.tool_tracks = start_tracks(solver) if self.scene.sofablend.record_tool_motion else []
            self.sample(topology_changed=True)
        except Exception:
            self.close()
            raise

    @property
    def end(self):
        return ceil(self.frame)

    def sample(self, *, topology_changed):
        seconds = (self.solver.steps - self.first_step) * self.solver.interval / self.solver.count
        frame = self.start + seconds * self.fps
        for track in self.tracks:
            track.sample(frame, self.frame, topology_changed)
        for track in self.tool_tracks:
            track.sample(frame)
        self.frame = frame

    def capture_tools(self):
        for track in self.tool_tracks:
            track.capture()

    def write_stage(self):
        with self.path.open("w", encoding="ascii", newline="\n") as output:
            output.write(f'#usda 1.0\n(\n    startTimeCode = {self.start}\n    endTimeCode = {self.end}\n'
                         f'    timeCodesPerSecond = {self.fps:.12g}\n    framesPerSecond = {self.fps:.12g}\n'
                         '    upAxis = "Z"\n    metersPerUnit = 1\n)\n')
            for track in self.tracks:
                track.write_prim(output)

    def attach(self):
        existing = set(bpy.data.cache_files)
        result = bpy.ops.cachefile.open(filepath=str(self.path))
        cache = next((item for item in bpy.data.cache_files if item not in existing), None)
        if result != {"FINISHED"} or cache is None:
            raise RuntimeError("Blender could not open the SOFA recording")
        pending = []
        try:
            cache.filepath = timeline.cache_path(self.path)
            for track in self.tracks:
                obj = track.obj
                timeline.validate_cache_target(obj)
                old = timeline.cache_modifier(obj)
                new = obj.modifiers.new(name=timeline.CACHE_NAME, type="MESH_SEQUENCE_CACHE")
                pending.append((obj, old, new))
                new.cache_file = cache
                new.object_path = f"/{track.name}"
                new.read_data = {"VERT", "POLY"}
                obj.modifiers.move(len(obj.modifiers) - 1, 0)
            self.motion_count = attach_actions(self.tool_tracks)
        except Exception:
            for obj, _, new in reversed(pending):
                obj.modifiers.remove(new)
            bpy.data.cache_files.remove(cache)
            raise
        for obj, old, new in pending:
            if old is not None:
                obj.modifiers.remove(old)
            new.name = timeline.CACHE_NAME
        self.committed = True
        self.scene.frame_start = min(self.scene.frame_start, self.start)
        self.scene.frame_end = max(self.scene.frame_end, self.end)
        self.scene.frame_set(self.start)

    def finish(self):
        self.solver.recording = None
        try:
            try:
                self.write_stage()
            finally:
                session.stop()
            self.attach()
        finally:
            self.close()

    def close(self):
        self.files.close()
        if not self.committed:
            self.path.unlink(missing_ok=True)
            self.folder.rmdir()


class SOFABLEND_OT_record_live(bpy.types.Operator):
    bl_idname = "sofablend.record_live"
    bl_label = "Record Live"
    bl_description = "Record live SOFA mesh deformation and cuts from the current timeline frame"

    @classmethod
    def poll(cls, context):
        current = session.active
        return (timeline.running_bake is None and context.mode == "OBJECT"
                and bool(context.scene.sofablend.bodies)
                and (current is None or (current.scene == context.scene and current.recording is None)))

    def execute(self, context):
        started = session.active is None
        try:
            if context.screen and context.screen.is_animation_playing:
                bpy.ops.screen.animation_cancel(restore_frame=False)
            if started:
                session.play(context)
            current = session.active
            current.recording = Recording(current)
            current.paused = False
            session.redraw()
        except (OSError, RuntimeError, ValueError) as error:
            if started:
                session.stop()
            self.report({"ERROR"}, str(error).splitlines()[0])
            return {"CANCELLED"}
        return {"FINISHED"}


class RecordingOperator:
    @classmethod
    def poll(cls, context):
        current = session.active
        return current is not None and current.scene == context.scene and current.recording is not None


class SOFABLEND_OT_finish_recording(RecordingOperator, bpy.types.Operator):
    bl_idname = "sofablend.finish_recording"
    bl_label = "Finish Recording"
    bl_description = "Stop live Play and attach the recorded geometry to the Blender timeline"
    bl_options = {"UNDO"}

    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        if session.active.refining_cut:
            cls.poll_message_set("Wait for MeshRefinement to finish")
            return False
        return True

    def execute(self, _context):
        recording = session.active.recording
        try:
            recording.finish()
        except (OSError, RuntimeError, ValueError) as error:
            self.report({"ERROR"}, str(error).splitlines()[0])
            return {"CANCELLED"}
        motion = f" with {recording.motion_count} animated tools" if recording.motion_count else ""
        self.report({"INFO"}, f"Recorded SOFA frames {recording.start}–{recording.end}{motion}")
        return {"FINISHED"}


class SOFABLEND_OT_cancel_recording(RecordingOperator, bpy.types.Operator):
    bl_idname = "sofablend.cancel_recording"
    bl_label = "Cancel Recording"
    bl_description = "Discard the recording and stop live Play"

    def execute(self, _context):
        session.stop()
        return {"FINISHED"}


CLASSES = (SOFABLEND_OT_record_live, SOFABLEND_OT_finish_recording, SOFABLEND_OT_cancel_recording)
