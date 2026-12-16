# SPDX-License-Identifier: GPL-3.0-or-later
from contextlib import ExitStack
from math import ceil
import re
from shutil import copyfileobj
from tempfile import TemporaryFile

import bpy
import numpy as np

from . import session, timeline
from .cut_appearance import REST_NORMAL, REST_POSITION
from .rest_textures import REST_GENERATED, REST_OBJECT, TEXTURE_BOUND
from .scene_build import mesh_coordinates, uses_smooth_shading
from .tool_motion import attach_actions, start_tracks


class MeshTrack:
    attributes = ("point3f[] points", "int[] faceVertexCounts", "int[] faceVertexIndices")

    def __init__(self, obj, index, files, folder, *, cuttable):
        self.obj = obj
        self.name = f"Mesh_{index:03d}"
        self.streams = [files.enter_context(TemporaryFile(mode="w+t", encoding="ascii", dir=folder))
                        for _ in self.attributes]
        self.normals = (files.enter_context(TemporaryFile(mode="w+t", encoding="ascii", dir=folder))
                        if cuttable or uses_smooth_shading(obj.data) else None)
        uv_names = [layer.name for layer in obj.data.uv_layers]
        if cuttable and not uv_names:
            uv_names.append("UVMap")
        self.uvs = {
            name: files.enter_context(TemporaryFile(mode="w+t", encoding="ascii", dir=folder))
            for name in uv_names if re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name) and name != "material_index"
        }
        self.face_materials = (files.enter_context(TemporaryFile(mode="w+t", encoding="ascii", dir=folder))
                               if cuttable else None)
        self.rest_attributes = {
            name: files.enter_context(TemporaryFile(mode="w+t", encoding="ascii", dir=folder))
            for name in (REST_POSITION, REST_NORMAL, REST_GENERATED, REST_OBJECT, TEXTURE_BOUND)
            if obj.data.attributes.get(name) is not None or cuttable
        }
        self.materials = []
        self.previous_uvs = {}
        self.previous_rest = {}
        self.previous_geometry = None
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
                if self.previous_geometry is not None:
                    # Prevent USD from blending across a cut that retains the same vertex count.
                    before_cut = frame - min(0.001, (frame - previous_frame) / 2)
                    self.write_geometry(before_cut, *self.previous_geometry)
                    for name, stream in self.uvs.items():
                        self.write_sample(stream, before_cut, self.previous_uvs[name])
                    for name, stream in self.rest_attributes.items():
                        self.write_sample(stream, before_cut, self.previous_rest[name])
                for stream, values in zip(self.streams[1:], topology):
                    self.write_sample(stream, frame, ",".join(map(str, values.tolist())))
                self.topology = topology
                for name, stream in self.uvs.items():
                    values = np.zeros(len(mesh.loops) * 2, dtype=np.float32)
                    layer = mesh.uv_layers.get(name)
                    if layer is not None:
                        layer.uv.foreach_get("vector", values)
                    self.previous_uvs[name] = ",".join("(%.9g,%.9g)" % tuple(pair)
                                                        for pair in values.reshape(-1, 2).tolist())
                    self.write_sample(stream, frame, self.previous_uvs[name])
                for name, stream in self.rest_attributes.items():
                    size = len(mesh.loops) if name == REST_NORMAL else len(mesh.vertices)
                    scalar = name == TEXTURE_BOUND
                    values = np.zeros(size if scalar else size * 3, dtype=np.float32)
                    attribute = mesh.attributes.get(name)
                    if attribute is not None:
                        attribute.data.foreach_get("value" if scalar else "vector", values)
                    if scalar:
                        self.previous_rest[name] = ",".join("%.9g" % value for value in values.tolist())
                    else:
                        self.previous_rest[name] = ",".join("(%.9g,%.9g,%.9g)" % tuple(vector)
                                                             for vector in values.reshape(-1, 3).tolist())
                    self.write_sample(stream, frame, self.previous_rest[name])
                if self.face_materials is not None:
                    indices = np.empty(len(mesh.polygons), dtype=np.int32)
                    mesh.polygons.foreach_get("material_index", indices)
                    self.write_sample(self.face_materials, frame, ",".join(map(str, indices.tolist())))
                    self.materials = [slot.material for slot in self.obj.material_slots]
        points = ",".join("(%.9g,%.9g,%.9g)" % tuple(point) for point in mesh_coordinates(mesh).tolist())
        normals = None
        if self.normals is not None:
            corners = np.empty(len(mesh.loops) * 3, dtype=np.float32)
            mesh.corner_normals.foreach_get("vector", corners)
            normals = ",".join("(%.7g,%.7g,%.7g)" % tuple(normal) for normal in corners.reshape(-1, 3).tolist())
        self.write_geometry(frame, points, normals)
        self.previous_geometry = points, normals

    def write_geometry(self, frame, points, normals):
        self.write_sample(self.streams[0], frame, points)
        if self.normals is not None:
            self.write_sample(self.normals, frame, normals)

    @staticmethod
    def write_sample(stream, frame, values):
        stream.write(f"        {frame:.12g}: [{values}],\n")

    def write_prim(self, output):
        output.write(f'def Mesh "{self.name}" {{\n    uniform token subdivisionScheme = "none"\n')
        tracks = list(zip(self.attributes, self.streams))
        if self.normals is not None:
            output.write('    normal3f[] normals (interpolation = "faceVarying")\n')
            tracks.append(("normal3f[] normals", self.normals))
        for name, stream in self.uvs.items():
            output.write(f'    texCoord2f[] primvars:{name} (interpolation = "faceVarying")\n')
            tracks.append((f"texCoord2f[] primvars:{name}", stream))
        for name, stream in self.rest_attributes.items():
            interpolation = "faceVarying" if name == REST_NORMAL else "vertex"
            data_type = "float" if name == TEXTURE_BOUND else "float3"
            output.write(f'    {data_type}[] primvars:{name} (interpolation = "{interpolation}")\n')
            tracks.append((f"{data_type}[] primvars:{name}", stream))
        if self.face_materials is not None:
            output.write('    int[] primvars:material_index (interpolation = "uniform")\n')
            tracks.append(("int[] primvars:material_index", self.face_materials))
        for attribute, stream in tracks:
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
            cuttable_objects = {body.obj for index in solver.interaction.cuttable
                                for body in solver.interaction.body_outputs[index]}
            self.tracks = [MeshTrack(body.obj, i, self.files, self.folder, cuttable=body.obj in cuttable_objects)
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
        added_slots = []
        try:
            cache.filepath = timeline.cache_path(self.path)
            for track in self.tracks:
                obj = track.obj
                timeline.validate_cache_target(obj)
                for material in track.materials[len(obj.data.materials):]:
                    obj.data.materials.append(material)
                    added_slots.append(obj.data)
                old = timeline.cache_modifier(obj)
                new = obj.modifiers.new(name=timeline.CACHE_NAME, type="MESH_SEQUENCE_CACHE")
                pending.append((obj, old, new))
                new.cache_file = cache
                new.object_path = f"/{track.name}"
                new.read_data = {"VERT", "POLY"}
                if track.uvs:
                    new.read_data |= {"UV"}
                if track.face_materials is not None or track.rest_attributes:
                    new.read_data |= {"ATTRIBUTES"}
                obj.modifiers.move(len(obj.modifiers) - 1, 0)
            self.motion_count = attach_actions(self.tool_tracks)
        except Exception:
            for obj, _, new in reversed(pending):
                obj.modifiers.remove(new)
            for mesh in reversed(added_slots):
                mesh.materials.pop(index=len(mesh.materials) - 1)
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
