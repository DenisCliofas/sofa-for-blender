# SPDX-License-Identifier: GPL-3.0-or-later
from contextlib import ExitStack
from pathlib import Path
from shutil import copy2, rmtree
import struct
from tempfile import mkdtemp

import bpy
import numpy as np

from . import session
from .frames import sofa_to_object
from .rest_textures import release_texture_coordinates
from .scene_build import world_matrix


CACHE_NAME = "SOFA Timeline Cache"
running_bake = None


def cache_modifier(obj):
    modifier = obj.modifiers.get(CACHE_NAME)
    return modifier if modifier is not None and modifier.type in {"MESH_CACHE", "MESH_SEQUENCE_CACHE"} else None


def validate_cache_target(obj):
    if not obj.is_editable:
        raise ValueError(f"{obj.name} must be editable to attach a timeline cache")
    if obj.modifiers.get(CACHE_NAME) is not None and cache_modifier(obj) is None:
        raise ValueError(f"{obj.name} already has a modifier named {CACHE_NAME}")


def cache_folder(scene):
    directory = scene.sofablend.timeline_cache_directory.strip() or "//sofablend-cache"
    if directory.startswith("//") and not bpy.data.filepath:
        raise ValueError("Save the Blender file or choose an absolute Cache Directory")
    root = Path(bpy.path.abspath(directory)).expanduser()
    if not root.is_absolute():
        raise ValueError("Choose an absolute Cache Directory or a path relative to the saved Blender file")
    root.mkdir(parents=True, exist_ok=True)
    return Path(mkdtemp(prefix="sofa-", dir=root))


class TimelineBake:
    def __init__(self, context):
        self.scene = context.scene
        self.start = self.scene.frame_start
        self.end = self.scene.frame_end
        self.restore_frame = (self.scene.frame_current, self.scene.frame_subframe)
        self.seconds = self.scene.render.fps_base / self.scene.render.fps
        self.frame = self.start
        self.files = ExitStack()
        self.paths = []
        self.outputs = []
        self.solver = None
        self.folder = None
        self.committed = False
        self.closed = False
        try:
            self.folder = cache_folder(self.scene)
            self.scene.frame_set(self.start)
            self.solver = session.Session(context, frame_seconds=self.seconds)
            count = self.end - self.start + 1
            times = (np.arange(count, dtype=float) * self.seconds).astype(">f4").tobytes()
            offset = 0
            for index, body in enumerate(self.solver.bodies, 1):
                validate_cache_target(body.obj)
                name = bpy.path.clean_name(body.obj.name)[:64]
                path = self.folder / f"{index:03d}-{name}.mdd"
                self.paths.append(path)
                stream = self.files.enter_context(path.open("wb"))
                vertices = len(body.rest)
                stream.write(struct.pack(">ii", count, vertices))
                stream.write(times)
                stream.write(np.asarray(body.rest, dtype=">f4").tobytes())
                self.outputs.append((body, path, stream, slice(offset, offset + vertices)))
                offset += vertices
        except Exception:
            self.close()
            raise

    def advance(self, context):
        if context.scene != self.scene:
            raise RuntimeError("Keep the bake in its starting scene")
        if self.frame >= self.end:
            return True
        self.frame += 1
        self.scene.frame_set(self.frame)
        depsgraph = context.evaluated_depsgraph_get()
        self.solver.step(depsgraph=depsgraph)
        for body, _, stream, span in self.outputs:
            matrix = world_matrix(body.obj, depsgraph)
            if matrix.determinant() == 0:
                raise ValueError(f"{body.obj.name} has a singular transform on frame {self.frame}")
            points = sofa_to_object(self.solver.frame_positions[span], matrix, self.solver.scale)
            stream.write(np.asarray(points, dtype=">f4").tobytes())
        return self.frame == self.end

    def finish(self):
        self.files.close()
        pending = []
        try:
            for body, path, _, _ in self.outputs:
                obj = body.obj
                old = cache_modifier(obj)
                new = obj.modifiers.new(name=CACHE_NAME, type="MESH_CACHE")
                pending.append((obj, old, new))
                new.cache_format = "MDD"
                new.filepath = cache_path(path)
                new.time_mode = "FRAME"
                new.play_mode = "SCENE"
                new.frame_start = self.start
                new.frame_scale = self.scene.render.frame_map_old / self.scene.render.frame_map_new
                new.interpolation = "LINEAR"
                new.deform_mode = "OVERWRITE"
                new.forward_axis = "POS_Y"
                new.up_axis = "POS_Z"
                obj.modifiers.move(len(obj.modifiers) - 1, 0)
        except Exception:
            for obj, _, new in reversed(pending):
                obj.modifiers.remove(new)
            raise
        for obj, old, new in pending:
            if old is not None:
                obj.modifiers.remove(old)
            new.name = CACHE_NAME
        self.committed = True

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.files.close()
        finally:
            try:
                if self.solver is not None:
                    self.solver.close()
            finally:
                frame, subframe = self.restore_frame
                if (self.scene.frame_current, self.scene.frame_subframe) != self.restore_frame:
                    self.scene.frame_set(frame, subframe=subframe)
                if self.folder is not None and not self.committed:
                    for path in self.paths:
                        path.unlink(missing_ok=True)
                    self.folder.rmdir()


def cache_path(path):
    if bpy.data.filepath and Path(bpy.data.filepath).anchor.lower() == path.anchor.lower():
        return bpy.path.relpath(str(path), start=str(Path(bpy.data.filepath).parent)).replace("\\", "/")
    return str(path)


class SOFABLEND_OT_bake_timeline(bpy.types.Operator):
    bl_idname = "sofablend.bake_timeline"
    bl_label = "Bake Timeline"
    bl_description = "Bake SOFA deformation to a Blender mesh cache using the scene frame range"
    bl_options = {"UNDO"}

    @classmethod
    def poll(cls, context):
        return (session.active is None and running_bake is None and context.mode == "OBJECT"
                and bool(context.scene.sofablend.bodies))

    def execute(self, context):
        bake = None
        try:
            bake = TimelineBake(context)
            try:
                while not bake.advance(context):
                    pass
                bake.finish()
            finally:
                bake.close()
        except (OSError, RuntimeError, ValueError) as error:
            session.remember_failure(error, bake.solver if bake is not None else None)
            self.report({"ERROR"}, session.status)
            return {"CANCELLED"}
        self.report({"INFO"}, f"Baked frames {bake.start}–{bake.end} for {len(bake.outputs)} SOFA meshes")
        return {"FINISHED"}

    def invoke(self, context, _event):
        global running_bake
        try:
            if context.screen.is_animation_playing:
                bpy.ops.screen.animation_cancel(restore_frame=False)
            self.bake = TimelineBake(context)
        except (OSError, RuntimeError, ValueError) as error:
            session.remember_failure(error)
            self.report({"ERROR"}, session.status)
            return {"CANCELLED"}
        self.wm = context.window_manager
        self.timer = self.wm.event_timer_add(0.01, window=context.window)
        running_bake = self
        self.wm.modal_handler_add(self)
        session.redraw()
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if running_bake is not self:
            return {"CANCELLED"}
        if event.type == "ESC" and event.value == "PRESS":
            self.close()
            return {"CANCELLED"}
        if event.type == "TIMER":
            try:
                if self.bake.advance(context):
                    self.bake.finish()
                    self.close()
                    self.report({"INFO"}, f"Baked frames {self.bake.start}–{self.bake.end}")
                    return {"FINISHED"}
            except (OSError, RuntimeError, ValueError) as error:
                session.remember_failure(error, self.bake.solver)
                self.close()
                self.report({"ERROR"}, session.status)
                return {"CANCELLED"}
            session.redraw()
        return {"RUNNING_MODAL"}

    def cancel(self, _context):
        self.close()

    def close(self):
        global running_bake
        if running_bake is self:
            running_bake = None
            self.wm.event_timer_remove(self.timer)
            self.bake.close()
            session.redraw()


class SOFABLEND_OT_remove_timeline_cache(bpy.types.Operator):
    bl_idname = "sofablend.remove_timeline_cache"
    bl_label = "Remove Timeline Cache"
    bl_description = "Remove SOFA cache modifiers from this scene and retain the cache files"
    bl_options = {"UNDO"}

    @classmethod
    def poll(cls, context):
        return session.active is None and running_bake is None and context.mode == "OBJECT"

    def execute(self, context):
        for obj in context.scene.objects:
            modifier = cache_modifier(obj)
            if modifier is not None and obj.is_editable:
                obj.modifiers.remove(modifier)
                if obj.type == "MESH":
                    release_texture_coordinates(obj.data)
        return {"FINISHED"}


class SOFABLEND_OT_collect_timeline_caches(bpy.types.Operator):
    bl_idname = "sofablend.collect_timeline_caches"
    bl_label = "Collect Cache Files"
    bl_description = "Copy this scene's SOFA caches beside the saved Blender file and use relative paths"
    bl_options = {"UNDO"}

    @classmethod
    def poll(cls, context):
        return (session.idle() and context.mode == "OBJECT" and bool(bpy.data.filepath)
                and any(cache_modifier(obj) is not None for obj in context.scene.objects))

    def execute(self, context):
        root = Path(bpy.data.filepath).resolve().parent / "sofablend-cache"
        targets = {}
        changes = []
        folder = None
        try:
            if root.resolve() != root:
                raise ValueError("Use a local sofablend-cache folder beside the Blender file")
            for obj in context.scene.objects:
                modifier = cache_modifier(obj)
                if modifier is None:
                    continue
                target = modifier if modifier.type == "MESH_CACHE" else modifier.cache_file
                if target is None or not target.filepath:
                    raise ValueError(f"{obj.name} has no SOFA cache file")
                owner = target.id_data
                if not owner.is_editable:
                    raise ValueError(f"{obj.name} uses a linked SOFA cache. Make it local first.")
                source = Path(bpy.path.abspath(target.filepath, library=owner.library)).resolve()
                if not source.is_file():
                    raise ValueError(f"Cache file missing for {obj.name}: {source.name}")
                targets[target] = source

            copies = {}
            for source in dict.fromkeys(targets.values()):
                if source.is_relative_to(root):
                    copies[source] = source
                    continue
                if folder is None:
                    root.mkdir(exist_ok=True)
                    folder = Path(mkdtemp(prefix="collected-", dir=root))
                destination = folder / f"{len(copies) + 1:03d}-{source.name}"
                copy2(source, destination)
                copies[source] = destination
            for target, source in targets.items():
                new = "//" + copies[source].relative_to(root.parent).as_posix()
                if target.filepath != new:
                    changes.append((target, target.filepath))
                    target.filepath = new
        except (OSError, ValueError, RuntimeError) as error:
            for target, old in reversed(changes):
                target.filepath = old
            if folder is not None:
                rmtree(folder, ignore_errors=True)
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        self.report({"INFO"}, f"{len(copies)} SOFA cache files ready beside the Blender file. Save the project to keep the paths.")
        return {"FINISHED"}


def cancel_bake():
    if running_bake is not None:
        running_bake.close()
