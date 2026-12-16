# SPDX-License-Identifier: GPL-3.0-or-later
from math import ceil
import time
import traceback

import bpy
from bpy.app.handlers import persistent
import numpy as np

from .backend import Backend
from .cut_appearance import CutAppearance, OriginalBoundary, REST_POSITION, REST_NORMAL
from .frames import object_to_sofa, sofa_to_object
from .interaction import Interaction, TRANSFORM_CHANNELS
from .needle import NeedleInteraction
from .props import backend_paths
from .rest_textures import (
    anchor_materials, release_texture_coordinates, texture_space, write_attribute, write_texture_coordinates,
)
from .scene_build import (
    JAW_TAG, PLANE_TAG, SPHERE_TAG, build_scene, mesh_coordinates, mesh_triangles, plane_pose, rigid_pose,
    sphere_center, world_matrix,
)

active = None
status = ""
last_failure = ""


def remember_failure(error, solver=None):
    global status, last_failure
    status = str(error).split("\n", 1)[0] or type(error).__name__
    lines = ["SOFA for Blender failure", f"Blender {bpy.app.version_string}", status]
    if solver is not None:
        scope = "Timeline bake" if solver.timeline else "Live preview"
        dt = solver.interval / solver.count
        lines.extend((
            f"Mode: {scope}",
            f"Solver: {solver.solver_mode}",
            f"SOFA Python: {solver.backend.python_version}",
            f"Completed: {solver.steps} steps ({solver.steps * dt:.4f} s simulated)",
            f"During: {solver.step_activity}",
            f"Time step: {dt:.6g} s × {solver.count}",
            f"Last completed update: {solver.update_ms:.2f} ms, SOFA {solver.solve_ms:.2f} ms",
        ))
        if solver.solver_mode != "PENALTY":
            lines.append(f"Last completed constraint solve: {solver.contact_iterations}/{solver.contact_limit} iterations")
    last_failure = "\n".join(lines)


class Session:
    def __init__(self, context, *, frame_seconds=None):
        self.scene = context.scene
        self.timeline = frame_seconds is not None
        self.frame_positions = None
        context.view_layer.update()
        depsgraph = context.evaluated_depsgraph_get() if self.timeline else None
        spec, self.bodies, self.spheres, self.rigids = build_scene(self.scene, depsgraph)
        self.interaction = Interaction(self.scene, spec, self.bodies)
        self.jaw_spheres = {index: obj.parent for index, (obj, _) in enumerate(self.spheres) if JAW_TAG in obj}
        self.scale = self.scene.unit_settings.scale_length
        self.needles = NeedleInteraction(self.scene, spec["bodies"], self.scale)
        self.planes = [obj for obj in self.scene.objects if PLANE_TAG in obj]
        collider_objects = [obj for obj, _ in (*self.spheres, *self.rigids)] + self.planes + list(self.needles.needles)
        self.collider_transforms = {
            obj: (obj.rotation_mode, {name: tuple(getattr(obj, name)) for name in TRANSFORM_CHANNELS})
            for obj in collider_objects
        }
        spec["planes"] = [{"pose": plane_pose(obj, self.scale, depsgraph), "stiffness": obj.sofablend_plane_stiffness}
                          for obj in self.planes]
        self.box_jaws = [(jaw, obj, mesh_coordinates(jaw.data)) for obj, jaws in self.interaction.jaws.items()
                         for jaw in jaws if SPHERE_TAG not in jaw]
        spec["box_jaws"] = [{"vertices": object_to_sofa(vertices, world_matrix(jaw, depsgraph), self.scale).tolist(),
                             "triangles": mesh_triangles(jaw.data).tolist(),
                             "closed": obj.sofablend_grasper_closed}
                            for jaw, obj, vertices in self.box_jaws]
        self.count = self.scene.sofablend.substeps
        if self.timeline:
            self.count = max(1, ceil(frame_seconds / spec["dt"]))
            spec["dt"] = frame_seconds / self.count
        self.interval = spec["dt"] * self.count
        self.paused = False
        self.steps = 0
        self.recording = None
        self.solve_ms = self.transfer_ms = self.write_ms = 0.0
        self.update_ms = self.prepare_ms = self.record_ms = 0.0
        self.step_activity = "Preparing first update"
        self.contact_iterations = 0
        self.removed_tets = 0
        self.refined_tets = 0
        self.cut_notice = ""
        self.pending_step = None
        self.refining_cut = False
        self.cut_surfaces = {}
        self.rest_boundaries = {i: (body["vertices"], body["boundary"])
                                for i, body in enumerate(spec["bodies"]) if body["cuttable"]}
        self.cut_appearance = {}
        self.texture_spaces = {body.obj: texture_space(body.mesh) for body in self.bodies}
        self.solver_mode = spec["solver_mode"]
        self.contact_limit = spec["contact_iterations"]
        self.backend = Backend(*backend_paths(context))
        from .timeline import cache_modifier

        self.cache_visibility = [(modifier, modifier.show_viewport) for body in self.bodies
                                 if (modifier := cache_modifier(body.obj)) is not None]
        try:
            for modifier, _ in self.cache_visibility:
                modifier.show_viewport = False
            self.backend.build(spec)
            self.bind_rest_textures()
            if not self.timeline:
                self.needles.start_overlay()
        except Exception:
            try:
                self.backend.stop()
            finally:
                self.restore_cache_visibility()
                self.release_rest_textures()
            raise

    def bind_rest_textures(self):
        materials = [self.scene.sofablend.bodies[index].cut_material for index in self.interaction.cuttable]
        for body in self.bodies:
            write_texture_coordinates(body.mesh, body.rest, self.texture_spaces[body.obj])
            positions = object_to_sofa(body.rest, body.matrix, self.scale)
            write_attribute(body.mesh, REST_POSITION, positions)
            normals = np.empty(len(body.mesh.loops) * 3, dtype=np.float32)
            body.mesh.corner_normals.foreach_get("vector", normals)
            normals = normals.reshape(-1, 3) @ np.asarray(body.matrix.inverted().to_3x3())
            lengths = np.linalg.norm(normals, axis=1, keepdims=True)
            normals /= np.where(lengths > 0, lengths, 1)
            write_attribute(body.mesh, REST_NORMAL, normals, domain="CORNER")
            materials.extend(slot.material for slot in body.obj.material_slots)
        anchor_materials(materials)

    def step(self, *, background=False, defer_refinement=False, depsgraph=None):
        pending = self.pending_step is not None
        if pending:
            if not self.backend.step_ready():
                if time.perf_counter() - self.pending_step > 15:
                    operation = "MeshRefinement" if self.refining_cut else "SOFA update"
                    raise RuntimeError(f"{operation} did not finish in 15 seconds")
                return False
        else:
            self.step_started = time.perf_counter()
            self.step_activity = "Preparing update"
        for body in self.bodies:
            cut_surface = self.cut_surfaces.get(body.obj)
            expected = cut_surface[0] if cut_surface is not None else body.mesh
            if (body.obj.data != expected or body.obj.mode != "OBJECT"
                    or len(body.mesh.vertices) != len(body.rest)):
                raise RuntimeError("Keep simulation meshes in Object Mode with their original topology")
        if pending:
            self.apply_step(self.pending_step, refined=self.refining_cut)
            self.pending_step = None
            self.refining_cut = False
            return True
        if self.needles.stitches:
            from .stitch import finish_stitches

            completed = self.needles.advance_stitches(self.interval)
            bpy.context.view_layer.update()
            if completed:
                finish_stitches(completed)
        centers = [sphere_center(obj, self.scale, depsgraph) for obj, _ in self.spheres]
        poses = [rigid_pose(world_matrix(obj, depsgraph), self.scale) for obj, _ in self.rigids]
        commands = self.interaction.commands(self.scene.sofablend.grasp_stiffness)
        commands["needle_holds"] = self.needles.commands(self.interaction.positions)
        commands["planes"] = [plane_pose(obj, self.scale, depsgraph) for obj in self.planes]
        commands["closed_jaws"] = [index for index, grasper in self.jaw_spheres.items()
                                   if grasper.sofablend_grasper_closed]
        commands["box_jaws"] = [{"vertices": object_to_sofa(vertices, world_matrix(jaw, depsgraph), self.scale).tolist(),
                                 "closed": grasper.sofablend_grasper_closed}
                                for jaw, grasper, vertices in self.box_jaws]
        refined = bool(commands["refined_cuts"])
        actions = (
            ("refined cut", refined),
            ("cut stroke", any(entry["body"] is not None for entry in commands["cuts"])),
            ("blade sweep", any(entry["body"] is None for entry in commands["cuts"])),
            ("melting sphere", commands["melts"]),
            ("probe contact", commands["probe"] is not None),
            ("grip", commands["holds"]),
            ("needle grip", commands["needle_holds"]),
        )
        self.step_activity = ", ".join(name for name, enabled in actions if enabled) or "Physics update"
        if self.recording is not None:
            self.recording.capture_tools()
        start = time.perf_counter()
        self.prepare_ms = (start - self.step_started) * 1000
        background = background or (refined and defer_refinement)
        self.backend.begin_step(centers, poses, self.count, commands, background=background)
        if background:
            if refined:
                self.cut_notice = ""
            self.pending_step = start
            self.refining_cut = refined
            return False
        self.apply_step(start, refined=refined)
        return True

    def apply_step(self, start, *, refined):
        positions, reply = self.backend.finish_step()
        after_step = time.perf_counter()
        if self.timeline and reply["cuts"]:
            raise RuntimeError("Timeline cache requires fixed topology. Turn off the Blade and Melting Sphere before baking.")
        self.interaction.update_positions(positions, reply["added"])
        self.needles.positions = self.interaction.positions
        if refined:
            self.cut_notice = " ".join(reply["cut_notices"])
        for change in reply["cuts"]:
            self.update_cut_meshes(change)
        if self.timeline:
            self.frame_positions = positions
        else:
            self.write_live_meshes(positions)
        self.steps += self.count
        after_write = time.perf_counter()
        if self.recording is not None:
            self.recording.sample(topology_changed=bool(reply["cuts"]))
        complete = time.perf_counter()
        self.solve_ms = reply["solve_ms"]
        self.contact_iterations = reply["contact_iterations"]
        self.transfer_ms = max(0.0, (after_step - start) * 1000 - self.solve_ms)
        self.write_ms = (after_write - after_step) * 1000
        self.record_ms = (complete - after_write) * 1000 if self.recording is not None else 0.0
        self.update_ms = (complete - self.step_started) * 1000

    def write_live_meshes(self, positions):
        first = 0
        for body in self.bodies:
            last = first + len(body.rest)
            cut_surface = self.cut_surfaces.get(body.obj)
            if cut_surface is None:
                body.write(sofa_to_object(positions[first:last], body.matrix, self.scale))
            else:
                mesh, index, vertices = cut_surface
                coordinates = sofa_to_object(self.interaction.positions[index][vertices], body.matrix, self.scale)
                mesh.vertices.foreach_set("co", np.ascontiguousarray(coordinates, dtype=np.float32).ravel())
                mesh.update()
            first = last

    def update_cut_meshes(self, change):
        index = change["body"]
        boundary = np.asarray(change["boundary"], dtype=int).reshape(-1, 3)
        vertices, faces = np.unique(boundary.ravel(), return_inverse=True)
        self.interaction.update_surface(index, change["vertices"], boundary)
        self.needles.update_topology(index, boundary)
        self.removed_tets += change["removed"]
        if change["refined"]:
            self.refined_tets = change["refined"]
        ids = np.asarray(change["vertices"], dtype=int)
        rest = np.empty((int(ids.max()) + 1 if len(ids) else 0, 3))
        rest[ids] = np.asarray(change["rest"]).reshape(-1, 3)
        rest = rest[vertices]
        faces = faces.reshape(-1, 3)
        original = self.rest_boundaries[index]
        if isinstance(original, tuple):
            original = self.rest_boundaries[index] = OriginalBoundary(*original)
        cut_faces = original.cut_faces(rest, faces)
        for body in self.interaction.body_outputs[index]:
            previous = self.cut_surfaces.get(body.obj)
            if previous is None:
                mesh = bpy.data.meshes.new(f"{body.mesh.name} Cut Preview")
                self.cut_appearance[body.obj] = CutAppearance(
                    body.obj, body.mesh, body.matrix, self.scale, rest_vertices=body.rest,
                    projection_space=self.texture_spaces[body.obj],
                )
            else:
                mesh = previous[0]
                mesh.clear_geometry()
            self.cut_surfaces[body.obj] = (mesh, index, vertices)
            coordinates = sofa_to_object(self.interaction.positions[index][vertices], body.matrix, self.scale)
            faces_for_mesh = faces
            if body.matrix.determinant() < 0:
                faces_for_mesh = faces_for_mesh[:, ::-1]
            mesh.from_pydata(coordinates.tolist(), [], faces_for_mesh.tolist())
            material = self.scene.sofablend.bodies[index].cut_material
            self.cut_appearance[body.obj].apply(mesh, rest, faces_for_mesh, cut_faces, material)
            if previous is None:
                body.obj.data = mesh

    def close(self):
        try:
            try:
                if self.recording is not None:
                    self.recording.close()
            finally:
                self.backend.stop(cancel=self.pending_step is not None)
        finally:
            self.restore_cache_visibility()
            try:
                if not self.timeline:
                    self.restore_live_objects()
            finally:
                self.release_rest_textures()

    def restore_cache_visibility(self):
        for modifier, visible in self.cache_visibility:
            try:
                modifier.show_viewport = visible
            except ReferenceError:
                continue

    def release_rest_textures(self):
        from .timeline import cache_modifier

        for body in self.bodies:
            try:
                modifier = cache_modifier(body.obj)
                if modifier is None or modifier.type != "MESH_CACHE":
                    release_texture_coordinates(body.mesh)
            except ReferenceError:
                continue

    def restore_live_objects(self):
        self.needles.close_overlay()
        for obj, (rotation_mode, channels, closed) in self.interaction.graspers.items():
            try:
                obj.rotation_mode = rotation_mode
                for name, value in channels.items():
                    setattr(obj, name, value)
                obj.sofablend_grasper_closed = closed
            except ReferenceError:
                continue
        for obj, (rotation_mode, channels) in self.collider_transforms.items():
            try:
                obj.rotation_mode = rotation_mode
                for name, value in channels.items():
                    setattr(obj, name, value)
            except ReferenceError:
                continue
        for obj, (rotation_mode, channels, enabled) in self.interaction.cutters.items():
            try:
                obj.rotation_mode = rotation_mode
                for name, value in channels.items():
                    setattr(obj, name, value)
                obj.sofablend_cutter_enabled = enabled
            except ReferenceError:
                continue
        for body in self.bodies:
            cut_surface = self.cut_surfaces.get(body.obj)
            try:
                if cut_surface is not None and body.obj.data == cut_surface[0]:
                    body.obj.data = body.mesh
                body.obj.matrix_basis = body.basis
                if len(body.mesh.vertices) == len(body.rest):
                    body.write(body.rest)
            except ReferenceError:
                continue
            finally:
                if cut_surface is not None and cut_surface[0].users == 0:
                    bpy.data.meshes.remove(cut_surface[0])


def redraw():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def tick(*, background=False):
    if active is None:
        return None
    try:
        if bpy.context.scene != active.scene:
            stop(from_timer=True)
            return None
        pending = active.pending_step is not None
        if active.paused and (not pending or active.refining_cut):
            return 0.15
        if not pending:
            bpy.context.view_layer.update()
        complete = active.step(background=background, defer_refinement=True)
        if complete or (not pending and active.refining_cut):
            redraw()
        if not complete:
            return 0.004
        return max(0.001, active.interval - active.update_ms / 1000)
    except Exception as error:
        traceback.print_exc()
        remember_failure(error, active)
        stop(from_timer=True)
        return None


def live_tick():
    return tick(background=True)


def idle():
    from .timeline import running_bake

    return active is None and running_bake is None


def play(context, *, use_timer=True):
    global active, status
    from .timeline import running_bake

    if running_bake is not None:
        raise RuntimeError("Finish or cancel the timeline bake before starting live Play")
    if active is not None:
        if active.scene != context.scene:
            raise RuntimeError("SOFA is playing in another scene")
        active.paused = False
    else:
        active = Session(context)
        if use_timer:
            bpy.app.timers.register(live_tick, first_interval=active.interval)
    status = ""
    redraw()


def stop(*, from_timer=False):
    global active
    if active is None:
        return
    from .stitch import running_stitch
    from .tissue_tool import running_tool

    if running_stitch is not None:
        running_stitch.close(cancel=True)
    if running_tool is not None:
        running_tool.close()
    current, active = active, None
    if not from_timer and bpy.app.timers.is_registered(live_tick):
        bpy.app.timers.unregister(live_tick)
    current.close()
    redraw()


@persistent
def stop_before_change(_):
    global status
    from .timeline import cancel_bake

    cancel_bake()
    stop()
    status = ""


HANDLERS = (bpy.app.handlers.load_pre, bpy.app.handlers.save_pre,
            bpy.app.handlers.undo_pre, bpy.app.handlers.redo_pre)
