# SPDX-License-Identifier: GPL-3.0-or-later
import bmesh
import bpy
from bpy.props import BoolProperty

from . import session
from .scene_build import ATTACHMENT_PREFIX, FIXATION_PREFIX, body_mesh, fixation_groups

PIN_GROUP = f"{FIXATION_PREFIX}Pins"


def active_soft_body(context):
    settings = context.scene.sofablend
    if settings.active_body < len(settings.bodies):
        body = settings.bodies[settings.active_body]
        if body.kind == "SOFT":
            return body
    return None


def editing_tet_mesh(context, body):
    if context.mode != "EDIT_MESH" or body is None:
        return None
    try:
        obj = body_mesh(body, allow_edit=True)
    except ValueError:
        return None
    return obj if obj == context.edit_object else None


class SOFABLEND_OT_edit_pins(bpy.types.Operator):
    bl_idname = "sofablend.edit_pins"
    bl_label = "Edit Pins"
    bl_description = "Reveal the active soft body's tet mesh and select vertices to pin"
    bl_options = {"UNDO"}

    @classmethod
    def poll(cls, context):
        return session.idle() and context.mode == "OBJECT" and active_soft_body(context) is not None

    def execute(self, context):
        try:
            obj = body_mesh(active_soft_body(context))
        except ValueError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        layer = context.view_layer
        if obj.name not in layer.objects:
            self.report({"ERROR"}, "Enable the tet mesh collection in the current view layer")
            return {"CANCELLED"}
        hidden = obj.hide_get(view_layer=layer)
        obj.hide_set(False, view_layer=layer)
        if not obj.visible_get(view_layer=layer) or obj.hide_select:
            obj.hide_set(hidden, view_layer=layer)
            self.report({"ERROR"}, "Make the tet mesh visible and selectable in the Outliner")
            return {"CANCELLED"}
        for selected in context.selected_objects:
            selected.select_set(False, view_layer=layer)
        layer.objects.active = obj
        obj.select_set(True, view_layer=layer)
        context.tool_settings.mesh_select_mode = (True, False, False)
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="DESELECT")
        return {"FINISHED"}


class PinEditOperator:
    @classmethod
    def poll(cls, context):
        return session.idle() and editing_tet_mesh(context, active_soft_body(context)) is not None


class SOFABLEND_OT_set_pins(PinEditOperator, bpy.types.Operator):
    bl_idname = "sofablend.set_pins"
    bl_label = "Pin Selected"
    bl_options = {"UNDO"}
    unpin: BoolProperty(default=False, options={"HIDDEN", "SKIP_SAVE"})
    attachment: BoolProperty(default=False, options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        obj = context.edit_object
        group_name = PIN_GROUP
        if self.attachment:
            name = context.scene.sofablend.attachment_name.strip()
            if not name or len((ATTACHMENT_PREFIX + name).encode("utf-8")) > 63:
                self.report({"WARNING"}, "Enter an attachment name that fits a Blender vertex-group name")
                return {"CANCELLED"}
            group_name = ATTACHMENT_PREFIX + name
        geometry = bmesh.from_edit_mesh(obj.data)
        selected = [vertex for vertex in geometry.verts if vertex.select and not vertex.hide]
        if not selected:
            self.report({"WARNING"}, "Select vertices on the tet mesh first")
            return {"CANCELLED"}
        if self.unpin:
            if self.attachment:
                group = obj.vertex_groups.get(group_name)
                groups = {group.index} if group is not None else set()
            else:
                groups = fixation_groups(obj)
            layer = geometry.verts.layers.deform.active
            changed = 0
            if groups and layer is not None:
                for vertex in selected:
                    weights = vertex[layer]
                    pinned = groups.intersection(weights.keys())
                    for index in pinned:
                        del weights[index]
                    changed += bool(pinned)
            message = (f"Removed {changed:,} vertices from {group_name}" if self.attachment
                       else f"Unpinned {changed:,} vertices")
        else:
            group = obj.vertex_groups.get(group_name) or obj.vertex_groups.new(name=group_name)
            group_index = group.index
            geometry = bmesh.from_edit_mesh(obj.data)
            layer = geometry.verts.layers.deform.verify()
            # Creating the deform layer can invalidate existing BMesh vertex references.
            selected = [vertex for vertex in geometry.verts if vertex.select and not vertex.hide]
            for vertex in selected:
                vertex[layer][group_index] = 1.0
            message = (f"Marked {len(selected):,} vertices for {group_name}" if self.attachment
                       else f"Pinned {len(selected):,} vertices")
        bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
        self.report({"INFO"}, message)
        return {"FINISHED"}


class SOFABLEND_OT_finish_pins(PinEditOperator, bpy.types.Operator):
    bl_idname = "sofablend.finish_pins"
    bl_label = "Done Editing Pins"
    bl_options = {"UNDO"}

    def execute(self, context):
        obj = context.edit_object
        render = active_soft_body(context).render_mesh
        bpy.ops.object.mode_set(mode="OBJECT")
        layer = context.view_layer
        if render is not None and render.visible_get(view_layer=layer) and not render.hide_select:
            obj.select_set(False, view_layer=layer)
            obj.hide_set(True, view_layer=layer)
            render.select_set(True, view_layer=layer)
            layer.objects.active = render
        return {"FINISHED"}


def draw_fixations(layout, context, body):
    header, panel = layout.panel("sofablend_fixations", default_closed=context.mode != "EDIT_MESH")
    header.label(text="Fixations", icon="PINNED")
    if panel is None:
        return
    if editing_tet_mesh(context, body) is not None:
        row = panel.row(align=True)
        row.operator("sofablend.set_pins", text="Pin Selected", icon="PINNED")
        row.operator("sofablend.set_pins", text="Unpin Selected", icon="UNPINNED").unpin = True
        panel.prop(context.scene.sofablend, "attachment_name")
        row = panel.row(align=True)
        row.operator("sofablend.set_pins", text="Mark Attachment").attachment = True
        clear = row.operator("sofablend.set_pins", text="Clear Selected")
        clear.attachment = True
        clear.unpin = True
        panel.operator("sofablend.finish_pins")
    else:
        panel.operator("sofablend.edit_pins", icon="EDITMODE_HLT")


CLASSES = (SOFABLEND_OT_edit_pins, SOFABLEND_OT_set_pins, SOFABLEND_OT_finish_pins)
