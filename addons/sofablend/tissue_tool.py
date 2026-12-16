# SPDX-License-Identifier: GPL-3.0-or-later
import math

import blf
import bpy
from bpy_extras import view3d_utils
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import session

running_tool = None
PREVIEW_COLORS = {
    "GRAB": (0.25, 0.65, 1.0, 1.0),
    "POKE": (1.0, 0.82, 0.15, 1.0),
    "CUT": (1.0, 0.24, 0.20, 1.0),
}
MODES = tuple(PREVIEW_COLORS)


def over_viewport_controls(area, event):
    space = area.spaces.active
    visible = {"UI": space.show_region_ui, "TOOLS": space.show_region_toolbar}
    return any(visible.get(region.type) and region.width > 1
               and region.x <= event.mouse_x < region.x + region.width
               and region.y <= event.mouse_y < region.y + region.height for region in area.regions)


class SOFABLEND_OT_tissue_tool(bpy.types.Operator):
    bl_idname = "sofablend.tissue_tool"
    bl_label = "Tissue Tool"
    bl_description = "Grab, poke, or cut a running soft body in the viewport"

    @classmethod
    def poll(cls, context):
        if context.area is None or context.area.type != "VIEW_3D":
            return False
        current = session.active
        if is_active(context.area) or (current and current.scene == context.scene and not current.paused):
            return True
        cls.poll_message_set("Press Play to use the Tissue Tool")
        return False

    def invoke(self, context, event):
        global running_tool
        if running_tool is not None:
            running_tool.close()
            return {"FINISHED"}
        self.simulation = session.active
        self.settings = context.scene.sofablend
        self.area = context.area
        self.region = next(region for region in self.area.regions if region.type == "WINDOW")
        self.view = context.space_data.region_3d
        self.owns_left_click = False
        self.drag_depth = None
        self.cut_body = None
        self.stroke = []
        self.stroke_pixels = []
        self.preview = None
        self.handler = bpy.types.SpaceView3D.draw_handler_add(self.draw_preview, (), "WINDOW", "POST_PIXEL")
        running_tool = self
        context.window_manager.modal_handler_add(self)
        self.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def close(self):
        global running_tool
        if running_tool is not self:
            return
        bpy.types.SpaceView3D.draw_handler_remove(self.handler, "WINDOW")
        self.simulation.interaction.release_grab()
        self.simulation.interaction.probe = None
        running_tool = None
        session.redraw()

    def cancel(self, context):
        self.close()

    def modal(self, context, event):
        if running_tool is not self or session.active is not self.simulation:
            self.close()
            return {"CANCELLED"}
        if event.type == "ESC" and event.value == "PRESS":
            self.close()
            return {"FINISHED"}

        interaction = self.simulation.interaction
        if event.type == "BACK_SPACE" and event.value == "PRESS":
            interaction.pins.clear()
            return {"RUNNING_MODAL"}
        if event.type == "MIDDLEMOUSE" and event.value == "PRESS" and interaction.drag is not None:
            interaction.release_grab(pin=True)
            self.drag_depth = None
            return {"RUNNING_MODAL"}
        mouse = (event.mouse_x - self.region.x, event.mouse_y - self.region.y)
        in_viewport = (0 <= mouse[0] < self.region.width and 0 <= mouse[1] < self.region.height
                       and not over_viewport_controls(self.area, event))
        left_mouse = event.type == "LEFTMOUSE"
        if left_mouse and event.value == "RELEASE" and self.owns_left_click:
            self.owns_left_click = False
            if self.drag_depth is not None or self.stroke_pixels:
                if self.stroke_pixels and in_viewport and not self.simulation.paused:
                    self.advance_cut(context, mouse)
                if self.cut_body is not None and not self.simulation.paused:
                    try:
                        interaction.queue_cut(self.cut_body, self.stroke,
                                              refined=self.settings.tissue_cut_method == "REFINED")
                    except ValueError as error:
                        self.report({"WARNING"}, str(error))
                else:
                    interaction.release_grab()
                    interaction.probe = None
                self.cut_body = None
                self.stroke.clear()
                self.stroke_pixels.clear()
                self.drag_depth = None
                self.area.tag_redraw()
            return {"RUNNING_MODAL"}

        if not in_viewport:
            self.preview = None
            return {"PASS_THROUGH"}
        if left_mouse:
            if event.value != "PRESS":
                return {"RUNNING_MODAL"}
            self.owns_left_click = True
        unhandled = {"RUNNING_MODAL"} if left_mouse else {"PASS_THROUGH"}
        if (event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE"}
                and self.drag_depth is None and not self.stroke_pixels):
            if event.ctrl:
                index = MODES.index(self.settings.tissue_mode)
                step = 1 if event.type == "WHEELUPMOUSE" else -1
                self.settings.tissue_mode = MODES[(index + step) % len(MODES)]
                self.area.tag_redraw()
                return {"RUNNING_MODAL"}
            if event.shift:
                previous = self.settings.tissue_radius_mm
                self.settings.tissue_radius_mm *= 1.2 if event.type == "WHEELUPMOUSE" else 1 / 1.2
                if self.preview is not None:
                    center, radius = self.preview
                    self.preview = (center, radius * self.settings.tissue_radius_mm / previous)
                self.area.tag_redraw()
                return {"RUNNING_MODAL"}
        if self.simulation.paused:
            return unhandled
        if self.stroke_pixels:
            if event.type == "MOUSEMOVE":
                self.advance_cut(context, mouse)
            return {"RUNNING_MODAL"}
        if self.drag_depth is not None and event.type == "MOUSEMOVE":
            point = view3d_utils.region_2d_to_location_3d(self.region, self.view, mouse, self.drag_depth)
            self.move(point)
            self.set_preview(mouse, point)
            return {"RUNNING_MODAL"}
        if (event.type != "MOUSEMOVE" and not left_mouse) or self.drag_depth is not None:
            return unhandled

        body, point, ray, normal = self.pick(context, mouse)
        self.preview = None
        if self.settings.tissue_mode == "CUT":
            if left_mouse:
                self.radius = self.settings.tissue_radius_mm * 0.001
                self.set_preview(mouse, self.sample_cut(mouse, body, point, ray))
                return {"RUNNING_MODAL"}
            self.set_preview(mouse, point if body in interaction.cuttable else self.view.view_location)
            return unhandled
        if body is None:
            return unhandled
        self.set_preview(mouse, point)
        if not left_mouse:
            return unhandled
        self.radius = self.settings.tissue_radius_mm * 0.001
        if self.settings.tissue_mode == "GRAB":
            if not interaction.grab(body, tuple(point * self.simulation.scale), self.radius):
                return unhandled
        elif body in interaction.colliding:
            # Approach along the surface normal so a grazing view cannot bury the probe.
            self.probe_normal = normal if normal.dot(ray) <= 0 else -normal
            self.move(point)
        else:
            return unhandled
        self.drag_depth = point.copy()
        return {"RUNNING_MODAL"}

    def pick(self, context, mouse):
        origin = view3d_utils.region_2d_to_origin_3d(self.region, self.view, mouse)
        ray = view3d_utils.region_2d_to_vector_3d(self.region, self.view, mouse)
        hit, point, normal, _, obj, _ = context.scene.ray_cast(context.evaluated_depsgraph_get(), origin, ray)
        body = self.simulation.interaction.pick_objects.get(obj.original) if hit else None
        return body, point, ray, normal

    def advance_cut(self, context, mouse):
        start = Vector(self.stroke_pixels[-1])
        end = Vector(mouse)
        distance = (end - start).length
        point = self.drag_depth if self.drag_depth is not None else self.view.view_location
        if distance > 0:
            # Sample between events so fast cursor movement can still find the surface.
            samples = math.ceil(distance / 6)
            for index in range(1, samples + 1):
                pixel = tuple(start.lerp(end, index / samples))
                body, point, ray, _ = self.pick(context, pixel)
                point = self.sample_cut(pixel, body, point, ray)
        self.set_preview(mouse, point)

    def sample_cut(self, mouse, body, point, ray):
        if self.cut_body is None and body in self.simulation.interaction.cuttable:
            self.cut_body = body
            self.drag_depth = point.copy()
            for pixel in self.stroke_pixels:
                self.extend_cut(self.cut_plane_point(pixel),
                                view3d_utils.region_2d_to_vector_3d(self.region, self.view, pixel))
        self.stroke_pixels.append(mouse)
        if self.cut_body is None:
            return self.view.view_location
        point = point if body == self.cut_body else self.cut_plane_point(mouse)
        self.extend_cut(point, ray)
        return point

    def cut_plane_point(self, mouse):
        return view3d_utils.region_2d_to_location_3d(self.region, self.view, mouse, self.drag_depth)

    def extend_cut(self, point, ray):
        start = point * self.simulation.scale
        self.stroke.append([tuple(start), tuple(start + ray * self.radius)])

    def move(self, point):
        interaction = self.simulation.interaction
        center = point * self.simulation.scale
        if interaction.drag is not None:
            interaction.move_grab(tuple(center))
        else:
            interaction.probe = {
                "center": tuple(center + self.probe_normal * (0.65 * self.radius)),
                "start": tuple(center + self.probe_normal * (1.1 * self.radius)),
                "radius": self.radius,
            }

    def set_preview(self, mouse, point):
        radius = self.settings.tissue_radius_mm * 0.001 / self.simulation.scale
        right = self.view.view_rotation @ Vector((radius, 0, 0))
        edge = view3d_utils.location_3d_to_region_2d(self.region, self.view, point + right)
        self.preview = (mouse, (edge - Vector(mouse)).length) if edge is not None else None
        self.area.tag_redraw()

    def draw_preview(self):
        if bpy.context.area != self.area or self.preview is None or session.active is not self.simulation:
            return
        (x, y), radius = self.preview
        vertices = [(x + radius * math.cos(i * math.tau / 40), y + radius * math.sin(i * math.tau / 40))
                    for i in range(41)]
        shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        batch = batch_for_shader(shader, "LINE_STRIP", {"pos": vertices})
        shader.bind()
        shader.uniform_float("color", PREVIEW_COLORS[self.settings.tissue_mode])
        batch.draw(shader)
        if len(self.stroke_pixels) > 1:
            pixels = self.stroke_pixels
            if self.settings.tissue_cut_method == "REFINED":
                pixels = [pixels[0], pixels[-1]]
            batch_for_shader(shader, "LINE_STRIP", {"pos": pixels}).draw(shader)
        blf.size(0, 12)
        blf.position(0, x + 10, y + 14, 0)
        blf.draw(0, self.settings.tissue_mode.title())


def is_active(area):
    return (running_tool is not None and running_tool.area == area
            and running_tool.simulation is session.active)


def register_keymap():
    wm = getattr(bpy.context, "window_manager", None)
    config = wm.keyconfigs.addon if wm is not None else None
    if config is not None:
        keymap = config.keymaps.new(name="3D View", space_type="VIEW_3D")
        keymap.keymap_items.new(SOFABLEND_OT_tissue_tool.bl_idname, "T", "PRESS", ctrl=True)


def unregister_keymap():
    if running_tool is not None:
        running_tool.close()
    wm = getattr(bpy.context, "window_manager", None)
    config = wm.keyconfigs.addon if wm is not None else None
    keymap = config.keymaps.get("3D View") if config is not None else None
    if keymap is not None:
        for item in list(keymap.keymap_items):
            if item.idname == SOFABLEND_OT_tissue_tool.bl_idname:
                keymap.keymap_items.remove(item)
