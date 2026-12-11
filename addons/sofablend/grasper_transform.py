# SPDX-License-Identifier: GPL-3.0-or-later
import bpy

from .scene_build import GRASPER_TAG


TRANSFORMS = {"G": "translate", "R": "rotate", "S": "resize"}


class SOFABLEND_OT_grasper_transform(bpy.types.Operator):
    bl_idname = "sofablend.grasper_transform"
    bl_label = "Transform Grasper"
    bl_description = "Transform the grasper, using wheel up to close and wheel down to open"

    key: bpy.props.EnumProperty(items=[(key, key, "") for key in TRANSFORMS])

    @classmethod
    def poll(cls, context):
        return (context.mode == "OBJECT" and context.object is not None
                and GRASPER_TAG in context.object and context.object.select_get()
                and context.area is not None and context.area.type == "VIEW_3D"
                and context.region is not None and context.region.type == "WINDOW")

    def invoke(self, context, event):
        self.grasper = context.object
        operator = getattr(bpy.ops.transform, TRANSFORMS[self.key])
        self.transform_id = operator.idname()
        result = operator("INVOKE_DEFAULT")
        if "RUNNING_MODAL" not in result:
            return result
        # Register after the transform to intercept the wheel before it reaches Blender's modal keymap.
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if not any(op.bl_idname == self.transform_id for op in context.window.modal_operators):
            return {"FINISHED", "PASS_THROUGH"}
        if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            self.grasper.sofablend_grasper_closed = event.type == "WHEELUPMOUSE"
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}


def register_keymap():
    wm = getattr(bpy.context, "window_manager", None)
    config = wm.keyconfigs.addon if wm is not None else None
    if config is not None:
        keymap = config.keymaps.new(name="Object Mode")
        for key in TRANSFORMS:
            item = keymap.keymap_items.new(SOFABLEND_OT_grasper_transform.bl_idname, key, "PRESS", head=True)
            item.properties.key = key


def unregister_keymap():
    wm = getattr(bpy.context, "window_manager", None)
    config = wm.keyconfigs.addon if wm is not None else None
    keymap = config.keymaps.get("Object Mode") if config is not None else None
    if keymap is not None:
        for item in list(keymap.keymap_items):
            if item.idname == SOFABLEND_OT_grasper_transform.bl_idname:
                keymap.keymap_items.remove(item)
