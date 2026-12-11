# SPDX-License-Identifier: GPL-3.0-or-later
from dataclasses import dataclass
from math import asin, cos, isclose, sin, sqrt, tau

import bpy
from bpy_extras import view3d_utils
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector
import numpy as np

from . import session, tissue_tool
from .scene_build import world_matrix

running_stitch = None


@dataclass(frozen=True)
class SurfacePoint:
    body: int
    point: Vector
    normal: Vector


@dataclass(frozen=True)
class StitchPath:
    entry: Vector
    tangent: Vector
    distance: float
    radius: float = 0
    inward: Vector | None = None

    def sample(self, travel):
        if not self.radius:
            return self.entry + travel * self.tangent, self.tangent, None
        angle = travel / self.radius
        point = self.entry + self.radius * (sin(angle) * self.tangent + (1 - cos(angle)) * self.inward)
        forward = cos(angle) * self.tangent + sin(angle) * self.inward
        inward = cos(angle) * self.inward - sin(angle) * self.tangent
        return point, forward, inward


@dataclass
class StitchPlan:
    path: StitchPath
    scale: float
    travel: float
    end: float

    @property
    def finished(self):
        return self.travel >= self.end

    def place(self, obj):
        point, tangent, inward = self.path.sample(self.travel)
        z = -tangent
        if inward is None:
            rotation = z.to_track_quat("Z", "Y").to_matrix()
        else:
            rotation = Matrix((inward, z.cross(inward), z)).transposed()
        obj.matrix_world = Matrix.Translation(point) @ rotation.to_4x4() @ Matrix.Scale(self.scale, 4)
        return point

    def advance(self, obj, dt, scene_scale):
        distance = obj.sofablend_stitch_speed_mm * 0.001 * dt / scene_scale
        self.travel = min(self.end, self.travel + distance)
        self.place(obj)


def make_plan(interaction, obj, entry, exit):
    matrix = world_matrix(obj)
    scale = matrix.to_scale()
    if matrix.determinant() <= 0 or any(not isclose(value, scale.x, rel_tol=1e-5) for value in scale):
        raise ValueError("Stitch requires positive, uniform needle scale")
    shape = interaction.needles[obj]
    delta = exit.point - entry.point
    length = delta.length
    if length * interaction.scale < 1e-6:
        raise ValueError("Choose a different exit point")
    chord = delta / length
    radius = shape.curve * scale.x
    if radius:
        half = length / (2 * radius)
        if half > 1 + 1e-7:
            raise ValueError("Entry and exit are farther apart than twice the Curve Radius")
        half = min(1.0, half)
        inward = -(entry.normal + exit.normal)
        inward -= chord * inward.dot(chord)
        if inward.length < 1e-5:
            inward = -entry.normal + chord * entry.normal.dot(chord)
        inward = inward.normalized() if inward.length > 1e-5 else chord.orthogonal().normalized()
        adjacent = sqrt(1 - half * half)
        tangent = chord * adjacent + inward * half
        radial = chord * half - inward * adjacent
        path = StitchPath(entry.point, tangent, 2 * radius * asin(half), radius, radial)
    else:
        path = StitchPath(entry.point, chord, length)

    approach = max(2 * shape.radius * scale.x, 0.0005 / interaction.scale)
    travel = path.distance + shape.length * scale.x + approach
    if radius and travel + approach >= tau * radius:
        raise ValueError("Shorten the curved needle or increase Curve Radius for this stitch")
    _, entry_direction, _ = path.sample(0)
    _, exit_direction, _ = path.sample(path.distance)
    if (entry_direction.dot(entry.normal) >= -interaction.targets[entry.body][1]
            or exit_direction.dot(exit.normal) <= interaction.targets[exit.body][1]):
        raise ValueError("Needle angle exceeds Puncture Tolerance at entry or exit")
    return StitchPlan(path, scale.x, -approach, travel)


def start_stitch(interaction, obj, plan):
    if interaction.punctures[obj]:
        raise ValueError("Withdraw the needle before starting a stitch")
    point = plan.place(obj)
    interaction.previous[obj] = np.asarray(point) * interaction.scale
    interaction.stitches[obj] = plan


def finish_stitches(objects):
    if running_stitch is not None and running_stitch.needle in objects:
        running_stitch.close()


def is_active(obj):
    return running_stitch is not None and running_stitch.needle == obj


class SOFABLEND_OT_stitch(bpy.types.Operator):
    bl_idname = "sofablend.stitch"
    bl_label = "Stitch"
    bl_description = "Click entry and exit points and advance the selected needle along the stitch"

    @classmethod
    def poll(cls, context):
        current = session.active
        return (current is not None and context.area is not None and context.area.type == "VIEW_3D"
                and (is_active(context.object)
                     or (not current.paused and context.object in current.needles.needles
                         and bool(current.needles.targets))))

    def invoke(self, context, _event):
        global running_stitch
        if running_stitch is not None:
            running_stitch.close(cancel=True)
            return {"FINISHED"}
        if tissue_tool.running_tool is not None:
            tissue_tool.running_tool.close()
        self.simulation = session.active
        self.needle = context.object
        self.area = context.area
        self.region = next(region for region in self.area.regions if region.type == "WINDOW")
        self.view = context.space_data.region_3d
        self.entry = self.exit = self.plan = None
        self.moving = False
        self.handler = bpy.types.SpaceView3D.draw_handler_add(self.draw_preview, (), "WINDOW", "POST_VIEW")
        running_stitch = self
        context.window_manager.modal_handler_add(self)
        self.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def close(self, *, cancel=False):
        global running_stitch
        if running_stitch is not self:
            return
        if cancel:
            self.simulation.needles.stitches.pop(self.needle, None)
        bpy.types.SpaceView3D.draw_handler_remove(self.handler, "WINDOW")
        running_stitch = None
        session.redraw()

    def cancel(self, _context):
        self.close(cancel=True)

    def modal(self, context, event):
        if running_stitch is not self or session.active is not self.simulation:
            self.close(cancel=True)
            return {"CANCELLED"}
        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            self.close(cancel=True)
            return {"FINISHED"}
        if self.moving or self.simulation.paused:
            return {"PASS_THROUGH"}
        click = event.type == "LEFTMOUSE" and event.value == "PRESS"
        if not click and event.type != "MOUSEMOVE":
            return {"PASS_THROUGH"}
        mouse = (event.mouse_x - self.region.x, event.mouse_y - self.region.y)
        if (not (0 <= mouse[0] < self.region.width and 0 <= mouse[1] < self.region.height)
                or tissue_tool.over_viewport_controls(self.area, event)):
            return {"PASS_THROUGH"}
        origin = view3d_utils.region_2d_to_origin_3d(self.region, self.view, mouse)
        ray = view3d_utils.region_2d_to_vector_3d(self.region, self.view, mouse)
        hit, point, normal, _, obj, _ = context.scene.ray_cast(context.evaluated_depsgraph_get(), origin, ray)
        body = self.simulation.interaction.pick_objects.get(obj.original) if hit else None
        self.exit = None
        self.plan = None
        if body not in self.simulation.needles.targets:
            self.area.tag_redraw()
            return {"PASS_THROUGH"}
        picked = SurfacePoint(body, point, normal.normalized())
        if self.entry is None:
            if click:
                self.entry = picked
                self.area.tag_redraw()
                return {"RUNNING_MODAL"}
            return {"PASS_THROUGH"}
        self.exit = picked
        try:
            self.plan = make_plan(self.simulation.needles, self.needle, self.entry, picked)
            if click:
                start_stitch(self.simulation.needles, self.needle, self.plan)
                self.moving = True
        except ValueError as error:
            if click:
                self.report({"WARNING"}, str(error))
        self.area.tag_redraw()
        return {"RUNNING_MODAL"} if click else {"PASS_THROUGH"}

    def draw_preview(self):
        if bpy.context.area != self.area or self.entry is None:
            return
        shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        shader.bind()
        shader.uniform_float("color", (1, 0.75, 0.1, 1))
        gpu.state.point_size_set(8)
        try:
            batch_for_shader(shader, "POINTS", {"pos": [self.entry.point]}).draw(shader)
        finally:
            gpu.state.point_size_set(1)
        if self.exit is not None:
            vertices = [self.entry.point, self.exit.point]
            if self.plan is None:
                shader.uniform_float("color", (1, 0.2, 0.15, 1))
            elif self.plan.path.radius:
                path = self.plan.path
                vertices = [path.sample(path.distance * step / 24)[0] for step in range(25)]
            batch_for_shader(shader, "LINE_STRIP", {"pos": vertices}).draw(shader)
