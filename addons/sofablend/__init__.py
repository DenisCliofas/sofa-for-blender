# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Denis Cliofas and contributors
bl_info = {
    "name": "SOFA for Blender",
    "version": (1, 0, 0),
    "blender": (4, 5, 0),
    "location": "3D Viewport > Sidebar > SOFA",
    "description": "Simulate tetrahedral soft bodies with the SOFA Framework",
    "category": "Physics",
}

import bpy

from . import grasper_transform, needle, props, session, timeline, tissue_tool, tools, ui


def register():
    for cls in (*props.CLASSES, *ui.CLASSES, grasper_transform.SOFABLEND_OT_grasper_transform):
        bpy.utils.register_class(cls)
    bpy.types.Scene.sofablend = bpy.props.PointerProperty(type=props.SofaSettings)
    bpy.types.Object.sofablend_sphere_radius_mm = bpy.props.FloatProperty(
        name="Radius (mm)", min=0.001, precision=3,
        description="World-space radius. Editing this scales the sphere uniformly",
        get=props.get_sphere_radius_mm, set=props.set_sphere_radius_mm,
    )
    bpy.types.Object.sofablend_sphere_contact_offset_mm = bpy.props.FloatProperty(
        name="Contact Offset (mm)", min=0, precision=3,
        description="CollisionModel contactDistance for this collider, added to the scene contact distance at Play",
    )
    bpy.types.Object.sofablend_capsule_radius_mm = bpy.props.FloatProperty(
        name="Radius (mm)", default=3, min=0.001, precision=3, update=tools.update_capsule,
        description="Radius of the capsule before object scaling",
    )
    bpy.types.Object.sofablend_capsule_length_mm = bpy.props.FloatProperty(
        name="Straight Length (mm)", default=8, min=0.001, precision=3, update=tools.update_capsule,
        description="Length between hemisphere centers along local Z before object scaling",
    )
    bpy.types.Object.sofablend_plane_stiffness = bpy.props.FloatProperty(
        name="Stiffness (N/m)", default=250, min=1, soft_max=2000,
        description="Restoring force per metre of penetration at each tissue vertex, applied at Play",
    )
    bpy.types.Object.sofablend_needle_radius_mm = bpy.props.FloatProperty(
        name="Radius (mm)", default=0.35, min=0.01, precision=3, update=needle.update_needle,
    )
    bpy.types.Object.sofablend_needle_shape = bpy.props.EnumProperty(
        name="Shape", items=[("STRAIGHT", "Straight", "Straight needle"), ("CURVED", "Curved", "Circular needle")],
        default="STRAIGHT", update=needle.update_needle,
    )
    bpy.types.Object.sofablend_needle_length_mm = bpy.props.FloatProperty(
        name="Length (mm)", default=14, min=0.1, precision=2, update=needle.update_needle,
        description="Shaft length measured along the centreline",
    )
    bpy.types.Object.sofablend_needle_curve_radius_mm = bpy.props.FloatProperty(
        name="Curve Radius (mm)", default=8, min=0.1, precision=2, update=needle.update_needle,
        description="Radius of the curved needle's centreline",
    )
    bpy.types.Object.sofablend_stitch_speed_mm = bpy.props.FloatProperty(
        name="Stitch Speed (mm/s)", default=5, min=0.1, soft_max=50, precision=2,
        description="Speed of automatic needle motion in millimetres per simulated second",
    )
    bpy.types.Object.sofablend_grasper_closed = bpy.props.BoolProperty(
        name="Closed", description="Close the jaws and hold nearby tissue during Play", update=tools.update_grasper,
    )
    bpy.types.Object.sofablend_cutter_enabled = bpy.props.BoolProperty(
        name="Active", description="Remove tetrahedra from cuttable bodies during Play",
    )
    tissue_tool.register_keymap()
    grasper_transform.register_keymap()
    for handlers in session.HANDLERS:
        handlers.append(session.stop_before_change)
    bpy.app.handlers.load_post.append(props.migrate_settings)
    bpy.app.handlers.save_pre.append(props.save_settings_version)
    if hasattr(bpy.data, "scenes"):
        props.migrate_settings()
    else:
        bpy.app.timers.register(props.migrate_settings)


def unregister():
    timeline.cancel_bake()
    grasper_transform.unregister_keymap()
    tissue_tool.unregister_keymap()
    session.stop()
    for handlers in session.HANDLERS:
        handlers.remove(session.stop_before_change)
    bpy.app.handlers.load_post.remove(props.migrate_settings)
    bpy.app.handlers.save_pre.remove(props.save_settings_version)
    if bpy.app.timers.is_registered(props.migrate_settings):
        bpy.app.timers.unregister(props.migrate_settings)
    del bpy.types.Scene.sofablend
    del bpy.types.Object.sofablend_sphere_radius_mm
    del bpy.types.Object.sofablend_sphere_contact_offset_mm
    del bpy.types.Object.sofablend_capsule_radius_mm
    del bpy.types.Object.sofablend_capsule_length_mm
    del bpy.types.Object.sofablend_plane_stiffness
    del bpy.types.Object.sofablend_needle_radius_mm
    del bpy.types.Object.sofablend_needle_shape
    del bpy.types.Object.sofablend_needle_length_mm
    del bpy.types.Object.sofablend_needle_curve_radius_mm
    del bpy.types.Object.sofablend_stitch_speed_mm
    del bpy.types.Object.sofablend_grasper_closed
    del bpy.types.Object.sofablend_cutter_enabled
    for cls in reversed((*props.CLASSES, *ui.CLASSES, grasper_transform.SOFABLEND_OT_grasper_transform)):
        bpy.utils.unregister_class(cls)
