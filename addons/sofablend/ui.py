# SPDX-License-Identifier: GPL-3.0-or-later
import bpy
from bpy.props import EnumProperty, StringProperty
from bpy_extras.io_utils import ImportHelper

from . import recording, session, stitch, timeline, tissue_tool
from .backend import Backend
from .fixations import CLASSES as FIXATION_CLASSES, active_soft_body, draw_fixations
from .gmsh_import import import_gmsh_mesh
from .needle import create_needle
from .props import backend_paths
from .refined_cut import SOFABLEND_OT_refined_cut
from .scene_build import (
    ARM_TAG, BLADE_TAG, CAPSULE_TAG, GRASPER_TAG, JAW_TAG, MELTER_TAG, NEEDLE_TAG, PLANE_TAG, SPHERE_TAG,
    body_mesh, rigid_meshes,
)
from .tetrahedralize import generate_tet_mesh
from .tissue_tool import SOFABLEND_OT_tissue_tool
from .tools import (
    add_active_collection, add_grasper_arms, add_selected_body, box_jaw_mesh, create_blade, create_capsule,
    create_demo, create_grasper, create_plane, create_sphere,
)


class SOFABLEND_OT_play(bpy.types.Operator):
    bl_idname = "sofablend.play"
    bl_label = "Play"

    @classmethod
    def poll(cls, context):
        current = session.active
        return (timeline.running_bake is None and context.mode == "OBJECT"
                and bool(context.scene.sofablend.bodies)
                and (current is None or (current.scene == context.scene and current.paused)))

    def execute(self, context):
        try:
            session.play(context)
        except Exception as error:
            print(error)
            session.remember_failure(error, session.active)
            self.report({"ERROR"}, session.status)
            return {"CANCELLED"}
        return {"FINISHED"}


class SOFABLEND_OT_pause(bpy.types.Operator):
    bl_idname = "sofablend.pause"
    bl_label = "Pause"

    @classmethod
    def poll(cls, context):
        current = session.active
        return current is not None and current.scene == context.scene and not current.paused

    def execute(self, context):
        if session.active is not None:
            session.active.paused = True
            session.redraw()
        return {"FINISHED"}


class SOFABLEND_OT_stop(bpy.types.Operator):
    bl_idname = "sofablend.stop"
    bl_label = "Stop"

    @classmethod
    def poll(cls, context):
        current = session.active
        return (current is not None and current.scene == context.scene
                and (current.recording is None or not current.refining_cut))

    def execute(self, context):
        if session.active is not None and session.active.recording is not None:
            return bpy.ops.sofablend.finish_recording()
        session.stop()
        return {"FINISHED"}


class StoppedOperator:
    @classmethod
    def poll(cls, context):
        return session.idle() and context.mode == "OBJECT"


class SOFABLEND_OT_demo(StoppedOperator, bpy.types.Operator):
    bl_idname = "sofablend.demo"
    bl_label = "Create Demo Flap"
    bl_options = {"UNDO"}

    def execute(self, context):
        _, sphere = create_demo(context.scene)
        for obj in context.selected_objects:
            obj.select_set(False)
        context.view_layer.objects.active = sphere
        sphere.select_set(True)
        if context.area and context.area.type == "VIEW_3D":
            view = context.space_data.region_3d
            view.view_location = (0, 0, 0.004 / context.scene.unit_settings.scale_length)
            view.view_distance = 0.055 / context.scene.unit_settings.scale_length
        return {"FINISHED"}


class SOFABLEND_OT_sphere(StoppedOperator, bpy.types.Operator):
    bl_idname = "sofablend.sphere"
    bl_label = "Add Sphere Collider"
    bl_options = {"UNDO"}

    def execute(self, context):
        sphere = create_sphere(context.scene, context.scene.cursor.location)
        for obj in context.selected_objects:
            obj.select_set(False)
        context.view_layer.objects.active = sphere
        sphere.select_set(True)
        return {"FINISHED"}


class SOFABLEND_OT_grasper(StoppedOperator, bpy.types.Operator):
    bl_idname = "sofablend.grasper"
    bl_label = "Add Grasper"
    bl_options = {"UNDO"}

    def execute(self, context):
        grasper = create_grasper(context.scene, context.scene.cursor.location)
        for obj in context.selected_objects:
            obj.select_set(False)
        context.view_layer.objects.active = grasper
        grasper.select_set(True)
        return {"FINISHED"}


class SOFABLEND_OT_add_collider(StoppedOperator, bpy.types.Operator):
    bl_idname = "sofablend.add_collider"
    bl_label = "Add Collider"
    bl_options = {"UNDO"}

    kind: EnumProperty(items=[
        ("CAPSULE", "Capsule", "Kinematic capsule with adjustable radius and straight length"),
        ("PLANE", "Plane", "Infinite floor or wall that pushes towards local positive Z"),
    ])

    def execute(self, context):
        scene = context.scene
        create = create_capsule if self.kind == "CAPSULE" else create_plane
        obj = create(scene, scene.cursor.location)
        for selected in context.selected_objects:
            selected.select_set(False)
        context.view_layer.objects.active = obj
        obj.select_set(True)
        return {"FINISHED"}


class SOFABLEND_OT_needle(StoppedOperator, bpy.types.Operator):
    bl_idname = "sofablend.needle"
    bl_label = "Add Needle"
    bl_options = {"UNDO"}

    def execute(self, context):
        obj = create_needle(context.scene, context.scene.cursor.location)
        for selected in context.selected_objects:
            selected.select_set(False)
        context.view_layer.objects.active = obj
        obj.select_set(True)
        return {"FINISHED"}


class SOFABLEND_OT_add_cutter(StoppedOperator, bpy.types.Operator):
    bl_idname = "sofablend.add_cutter"
    bl_label = "Add Cutting Tool"
    bl_options = {"UNDO"}

    kind: EnumProperty(items=[
        ("BLADE", "Blade", "Remove tetrahedra swept by the leading edge"),
        ("MELTER", "Melting Sphere", "Remove tetrahedra intersecting the sphere"),
    ])

    def execute(self, context):
        scene = context.scene
        if self.kind == "BLADE":
            obj = create_blade(scene, scene.cursor.location)
        else:
            obj = create_sphere(scene, scene.cursor.location, radius_metres=0.002, melting=True)
        for selected in context.selected_objects:
            selected.select_set(False)
        context.view_layer.objects.active = obj
        obj.select_set(True)
        return {"FINISHED"}


class SOFABLEND_OT_upgrade_grasper(StoppedOperator, bpy.types.Operator):
    bl_idname = "sofablend.upgrade_grasper"
    bl_label = "Upgrade Grasper Shape"
    bl_description = "Add hinged arms to the selected grasper"
    bl_options = {"UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.object
        return (super().poll(context) and obj is not None and GRASPER_TAG in obj
                and not any(ARM_TAG in child for child in obj.children))

    def execute(self, context):
        obj = context.object
        for jaw in obj.children:
            if JAW_TAG in jaw and SPHERE_TAG in jaw:
                mesh = box_jaw_mesh(jaw.name, obj[GRASPER_TAG])
                for material in jaw.data.materials:
                    mesh.materials.append(material)
                jaw.data = mesh
                del jaw[SPHERE_TAG]
        add_grasper_arms(obj)
        return {"FINISHED"}


class SOFABLEND_OT_add_body(StoppedOperator, bpy.types.Operator):
    bl_idname = "sofablend.add_body"
    bl_label = "Add Selected Mesh"
    bl_description = "Add the active mesh as a body and pick up its tetrahedral child"
    bl_options = {"UNDO"}

    def execute(self, context):
        try:
            add_selected_body(context)
        except (ValueError, RuntimeError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        return {"FINISHED"}


class SOFABLEND_OT_remove_body(StoppedOperator, bpy.types.Operator):
    bl_idname = "sofablend.remove_body"
    bl_label = "Remove Body"
    bl_options = {"UNDO"}

    def execute(self, context):
        settings = context.scene.sofablend
        if settings.active_body < len(settings.bodies):
            settings.bodies.remove(settings.active_body)
            settings.active_body = max(0, settings.active_body - 1)
        return {"FINISHED"}


class SOFABLEND_OT_add_collection(StoppedOperator, bpy.types.Operator):
    bl_idname = "sofablend.add_collection"
    bl_label = "Add Active Collection"
    bl_description = "Add the active Outliner collection and find its mesh pair"
    bl_options = {"UNDO"}

    def execute(self, context):
        try:
            add_active_collection(context)
        except ValueError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        return {"FINISHED"}


class SOFABLEND_OT_tetrahedralize(StoppedOperator, bpy.types.Operator):
    bl_idname = "sofablend.tetrahedralize"
    bl_label = "Generate Tet Mesh"
    bl_description = "Generate tetrahedra from a closed mesh with fTetWild inside Blender"
    bl_options = {"UNDO"}

    @classmethod
    def poll(cls, context):
        return super().poll(context) and active_soft_body(context) is not None

    def execute(self, context):
        try:
            _, count = generate_tet_mesh(context, active_soft_body(context))
        except (OSError, TypeError, ValueError, RuntimeError) as error:
            print(error)
            self.report({"ERROR"}, str(error).splitlines()[0])
            return {"CANCELLED"}
        self.report({"INFO"}, f"Generated {count:,} tetrahedra")
        return {"FINISHED"}


class SOFABLEND_OT_import_gmsh(StoppedOperator, bpy.types.Operator, ImportHelper):
    bl_idname = "sofablend.import_gmsh"
    bl_label = "Import Gmsh Mesh"
    bl_description = "Import first-order tetrahedra from a Gmsh volume mesh"
    bl_options = {"UNDO"}
    filename_ext = ".msh"
    filter_glob: StringProperty(default="*.msh", options={"HIDDEN"})
    units: EnumProperty(name="File Units", items=[
        ("SCENE", "Scene Units", "Use each file unit as one Blender unit"),
        ("MM", "Millimetres", "Treat each file unit as a millimetre"),
        ("CM", "Centimetres", "Treat each file unit as a centimetre"),
        ("M", "Metres", "Treat each file unit as a metre"),
    ], default="SCENE")
    destination: EnumProperty(name="Destination", items=[
        ("NEW", "New Soft Body", "Add the tet mesh to the active collection and register it as a Soft Body"),
        ("ACTIVE", "Active Soft Body", "Use the tet mesh in the selected Soft Body"),
    ], default="NEW")

    def draw(self, context):
        self.layout.prop(self, "units")
        self.layout.prop(self, "destination")

    def execute(self, context):
        try:
            count, regions = import_gmsh_mesh(context, self.filepath, self.units, self.destination)
        except (OSError, TypeError, ValueError, RuntimeError) as error:
            print(error)
            self.report({"ERROR"}, str(error).splitlines()[0])
            return {"CANCELLED"}
        self.report({"INFO"}, f"Imported {count:,} tetrahedra with {regions} physical volume groups")
        return {"FINISHED"}


class SOFABLEND_OT_check_runtime(StoppedOperator, bpy.types.Operator):
    bl_idname = "sofablend.check_runtime"
    bl_label = "Check SOFA Runtime"

    def execute(self, context):
        try:
            backend = Backend(*backend_paths(context))
            try:
                runtime = backend.check_runtime(context.scene.sofablend.solver_mode)
            finally:
                backend.stop()
        except Exception as error:
            print(error)
            session.remember_failure(error)
            self.report({"ERROR"}, session.status)
            return {"CANCELLED"}
        self.report({"INFO"}, f"SOFA {runtime['sofa_version']} and core plugins loaded with Python {backend.python_version}")
        return {"FINISHED"}


class SOFABLEND_OT_copy_failure(bpy.types.Operator):
    bl_idname = "sofablend.copy_failure"
    bl_label = "Copy Last Error"
    bl_description = "Copy the last simulation error and its diagnostic context"

    @classmethod
    def poll(cls, _context):
        return bool(session.last_failure)

    def execute(self, context):
        context.window_manager.clipboard = session.last_failure
        self.report({"INFO"}, "Copied SOFA diagnostics")
        return {"FINISHED"}


class SOFABLEND_UL_bodies(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        symbol = "HIDE_ON" if item.kind == "IGNORE" else "ERROR" if body_issue(item) else "CHECKMARK"
        row = layout.row()
        source = item.render_mesh or item.simulation_mesh or item.collection
        row.label(text=source.name if source else "Unassigned Body", icon=symbol)
        row.prop(item, "kind", text="")


def body_issue(body):
    try:
        if body.kind == "SOFT":
            body_mesh(body, allow_edit=True)
        elif body.kind == "RIGID" and body.collision_enabled:
            rigid_meshes(body)
    except ValueError as error:
        return str(error)
    return ""


def draw_body_settings(layout, body, enabled):
    if body.kind == "IGNORE":
        return
    if body.kind == "SOFT":
        header, material = layout.panel("sofablend_material", default_closed=True)
        header.label(text="Material")
        if material is not None:
            material.enabled = enabled
            for name in ("young_modulus", "poisson_ratio", "density", "rayleigh_mass", "rayleigh_stiffness"):
                material.prop(body, name)
        header, grasping = layout.panel("sofablend_grasping", default_closed=True)
        header.label(text="Grasping")
        if grasping is not None:
            grasping.enabled = enabled
            grasping.prop(body, "graspable")
        header, cutting = layout.panel("sofablend_cutting", default_closed=True)
        header.label(text="Cutting")
        if cutting is not None:
            cutting.enabled = enabled
            cutting.prop(body, "cuttable")
            cutting.prop(body, "cut_material")
            cutting.operator("sofablend.refined_cut")
        header, puncturing = layout.panel("sofablend_puncturing", default_closed=True)
        header.label(text="Puncturing")
        if puncturing is not None:
            puncturing.enabled = enabled
            puncturing.prop(body, "puncturable")
            if body.puncturable:
                puncturing.prop(body, "puncture_angle")
                puncturing.prop(body, "puncture_stiffness")

    header, collisions = layout.panel("sofablend_collisions", default_closed=True)
    header.label(text="Collisions")
    if collisions is not None:
        collisions.enabled = enabled
        collisions.prop(body, "collision_enabled")
        options = collisions.column()
        options.enabled = body.collision_enabled
        options.prop(body, "contact_offset_mm")
        if body.kind == "SOFT":
            options.prop(body, "self_collision")


def draw_gmsh_regions(layout, mesh):
    if mesh is None:
        return
    regions = mesh.get("gmsh_physical_regions")
    if not regions:
        return
    header, panel = layout.panel("sofablend_gmsh_regions", default_closed=True)
    header.label(text="Gmsh Volume Groups")
    if panel is not None:
        for tag, region in regions.items():
            row = panel.row()
            row.label(text=f"{tag} · {region['name'] or 'Unnamed'}")
            row.label(text=f"{len(region['tets']):,} tets")


def draw_physics_settings(layout, settings, enabled):
    iterative = settings.solver_mode != "DIRECT"
    penalty_contact = settings.solver_mode == "PENALTY"
    distances = ("alarm_distance_mm", "contact_distance_mm")
    friction = "preview_friction" if settings.solver_mode == "ITERATIVE" else "friction"
    sections = (
        ("linear_solver", "Solver", ("solver_mode",)),
        ("time", "Time & Gravity", ("dt", "substeps", "gravity")),
        ("contact", "Contact", distances + (("contact_stiffness",) if penalty_contact else (friction,))),
    )
    if not penalty_contact:
        sections += (("contact_solver", "Contact Solver", ("contact_iterations", "contact_tolerance_exponent")),)
    for identifier, title, properties in sections:
        header, panel = layout.panel(f"sofablend_physics_{identifier}", default_closed=identifier == "contact_solver")
        header.label(text=title)
        if panel is not None:
            panel.enabled = enabled
            for name in properties:
                panel.prop(settings, name)
            if identifier == "linear_solver" and iterative:
                panel.label(text="Attachments require Sparse LDL", icon="INFO")
                panel.label(text="Refined cuts may need Sparse LDL", icon="INFO")


def draw_timeline(layout, context, current):
    scene = context.scene
    take = current.recording if current is not None else None
    if take is not None:
        state = "Paused" if current.paused else "Recording"
        layout.label(text=f"{state} · Frames {take.start}–{take.end}", icon="REC")
        layout.operator("sofablend.finish_recording", icon="CHECKMARK")
        layout.operator("sofablend.cancel_recording", icon="X")
        return
    settings = scene.sofablend
    if not bpy.data.filepath and not settings.timeline_cache_directory:
        layout.label(text="Save the file or choose a cache folder", icon="INFO")
    layout.prop(settings, "timeline_cache_directory", text="", placeholder="Cache folder beside .blend")
    layout.prop(settings, "record_tool_motion")
    layout.operator("sofablend.record_live", icon="REC")
    if current is None:
        layout.separator()
        layout.label(text=f"Fixed topology · Frames {scene.frame_start}–{scene.frame_end}")
        layout.operator("sofablend.bake_timeline")
        if any(timeline.cache_modifier(obj) is not None for obj in scene.objects):
            layout.operator("sofablend.collect_timeline_caches", icon="FILE_FOLDER")
            layout.operator("sofablend.remove_timeline_cache", icon="X")


def draw_debug(layout, current):
    panel = layout.box()
    panel.label(text="Debug", icon="CONSOLE")
    if session.last_failure:
        panel.operator("sofablend.copy_failure", icon="COPYDOWN")
    if current is None:
        panel.label(text="Simulation stopped")
        return
    panel.label(text=f"{'Paused' if current.paused else 'Playing'} · {current.steps} steps")
    panel.label(text=f"Update  {current.update_ms:.2f} ms / {current.interval * 1000:.2f} ms budget")
    panel.label(text=f"SOFA  {current.solve_ms:.2f} ms")
    if current.removed_tets:
        panel.label(text=f"Removed tetrahedra  {current.removed_tets}")
    if current.refined_tets:
        panel.label(text=f"Tetrahedra after refined cut  {current.refined_tets}")
    if current.needles.needles:
        points = [point for group in current.needles.punctures.values() for point in group]
        entries = sum(point.entering for point in points)
        panel.label(text=f"Needle punctures  {entries} entry, {len(points) - entries} exit")
    panel.label(text=f"Prepare tools  {current.prepare_ms:.2f} ms")
    panel.label(text=f"Transfer & wait  {current.transfer_ms:.2f} ms")
    panel.label(text=f"Blender mesh write  {current.write_ms:.2f} ms")
    if current.recording is not None:
        panel.label(text=f"Record cache  {current.record_ms:.2f} ms")
    if current.solver_mode != "PENALTY":
        panel.label(text=f"Peak constraint iterations  {current.contact_iterations} / {current.contact_limit}")


class SOFABLEND_PT_main(bpy.types.Panel):
    bl_label = "SOFA for Blender"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "SOFA"

    def draw(self, context):
        layout = self.layout
        settings = context.scene.sofablend
        current = session.active
        tabs = layout.split(factor=0.89, align=True)
        main_tabs = tabs.row(align=True)
        for identifier in ("SIM", "PHYSICS", "TOOLS", "TIMELINE"):
            main_tabs.prop_enum(settings, "tab", identifier)
        tabs.prop(settings, "show_debug", text="", icon="CONSOLE", toggle=True)
        if timeline.running_bake is not None:
            bake = timeline.running_bake.bake
            label = f"Baking frame {bake.frame} of {bake.end}" if bake.scene == context.scene else "Baking another scene"
            layout.label(text=label, icon="TIME")
            layout.label(text="Esc to cancel")
            return
        if current is not None and current.scene != context.scene:
            layout.label(text="SOFA is playing in another scene", icon="INFO")
            return
        controls = layout.row(align=True)
        controls.operator("sofablend.play", icon="PLAY")
        controls.operator("sofablend.pause", icon="PAUSE")
        recording_live = current is not None and current.recording is not None
        controls.operator("sofablend.stop", text="Finish" if recording_live else "Stop",
                          icon="CHECKMARK" if recording_live else "CANCEL")
        if session.status:
            layout.label(text=session.status, icon="ERROR")
        if current is not None and current.cut_notice:
            layout.label(text=current.cut_notice, icon="INFO")
        if current is not None and current.refining_cut:
            layout.label(text="Resume Play to finish the cut" if current.paused else "Refining cut…", icon="TIME")
        if settings.show_debug:
            draw_debug(layout, current)
        if settings.tab == "SIM":
            fields = layout.column()
            fields.enabled = current is None
            row = fields.row()
            row.template_list("SOFABLEND_UL_bodies", "", settings, "bodies", settings, "active_body", rows=3)
            actions = row.column(align=True)
            actions.operator("sofablend.add_body", text="", icon="ADD")
            actions.operator("sofablend.remove_body", text="", icon="REMOVE")
            if settings.active_body < len(settings.bodies):
                item = settings.bodies[settings.active_body]
                issue = body_issue(item)
                if issue:
                    fields.label(text=issue, icon="ERROR")
                elif item.kind == "SOFT":
                    fields.label(text=f"Tet mesh: {body_mesh(item, allow_edit=True).name}", icon="CHECKMARK")
                if item.kind == "SOFT":
                    header, meshing = layout.panel("sofablend_tet_meshing", default_closed=not bool(issue))
                    header.label(text="Tetrahedralization")
                    if meshing is not None:
                        meshing.enabled = current is None
                        meshing.prop(item, "tet_edge")
                        meshing.operator("sofablend.tetrahedralize", icon="MESH_DATA")
                draw_body_settings(layout, item, current is None)
                if item.kind == "SOFT":
                    draw_fixations(layout, context, item)
                    draw_gmsh_regions(layout, item.simulation_mesh)
            else:
                fields.operator("sofablend.demo")
            header, advanced = layout.panel("sofablend_mesh_setup", default_closed=True)
            header.label(text="Advanced Mesh Setup")
            if advanced is not None:
                advanced.enabled = current is None
                advanced.operator("sofablend.add_collection", icon="OUTLINER_COLLECTION")
                if settings.active_body < len(settings.bodies):
                    item = settings.bodies[settings.active_body]
                    advanced.prop(item, "collection")
                    if item.kind == "SOFT":
                        advanced.prop(item, "render_mesh")
                        advanced.prop(item, "simulation_mesh")
            header, imports = layout.panel("sofablend_external_meshes", default_closed=True)
            header.label(text="Import Existing Tet Mesh")
            if imports is not None:
                imports.operator("sofablend.import_gmsh", icon="IMPORT")
        elif settings.tab == "TOOLS":
            header, tissue = layout.panel("sofablend_tissue_tool")
            header.label(text="Tissue Tool")
            if tissue is not None:
                tool_active = tissue_tool.is_active(context.area)
                tissue.operator("sofablend.tissue_tool", depress=tool_active)
                if tool_active:
                    tissue.row(align=True).prop(settings, "tissue_mode", expand=True)
                    if settings.tissue_mode == "CUT":
                        tissue.prop(settings, "tissue_cut_method")
                    tissue.prop(settings, "tissue_radius_mm",
                                text="Cut Depth (mm)" if settings.tissue_mode == "CUT" else "Radius (mm)")
                    if settings.tissue_mode == "GRAB":
                        tissue.prop(settings, "grasp_stiffness")
            obj = context.view_layer.objects.active
            if obj is not None and SPHERE_TAG in obj:
                header, collider = layout.panel("sofablend_sphere_settings")
                header.label(text=obj.name, icon="MESH_UVSPHERE")
                if collider is not None:
                    collider.enabled = current is None
                    if obj.sofablend_sphere_radius_mm > 0:
                        collider.prop(obj, "sofablend_sphere_radius_mm")
                    else:
                        collider.label(text="Use a positive, uniform sphere scale", icon="ERROR")
                    collider.prop(obj, "sofablend_sphere_contact_offset_mm")
            elif obj is not None and (CAPSULE_TAG in obj or PLANE_TAG in obj):
                header, collider = layout.panel("sofablend_quick_collider_settings")
                header.label(text=obj.name)
                if collider is not None:
                    collider.enabled = current is None
                    if CAPSULE_TAG in obj:
                        collider.prop(obj, "sofablend_capsule_radius_mm")
                        collider.prop(obj, "sofablend_capsule_length_mm")
                        collider.prop(obj, "sofablend_sphere_contact_offset_mm")
                    else:
                        collider.prop(obj, "sofablend_plane_stiffness")
            elif obj is not None and GRASPER_TAG in obj:
                header, grasper = layout.panel("sofablend_grasper_settings")
                header.label(text=obj.name)
                if grasper is not None:
                    grasper.prop(obj, "sofablend_grasper_closed", toggle=True)
                    grasper.prop(settings, "grasp_stiffness")
                    if not any(ARM_TAG in child for child in obj.children):
                        grasper.operator("sofablend.upgrade_grasper")
            elif obj is not None and NEEDLE_TAG in obj:
                header, needle = layout.panel("sofablend_needle_settings")
                header.label(text=obj.name)
                if needle is not None:
                    row = needle.row(align=True)
                    row.operator("sofablend.stitch", depress=stitch.is_active(obj))
                    row.prop(obj, "sofablend_stitch_speed_mm", text="mm/s")
                    if stitch.is_active(obj):
                        tool = stitch.running_stitch
                        if tool.moving:
                            needle.label(text="Needle moving", icon="PLAY")
                        else:
                            needle.label(text="Click entry" if tool.entry is None else "Click exit", icon="INFO")
                    dimensions = needle.column()
                    dimensions.enabled = current is None
                    dimensions.row(align=True).prop(obj, "sofablend_needle_shape", expand=True)
                    dimensions.prop(obj, "sofablend_needle_radius_mm")
                    dimensions.prop(obj, "sofablend_needle_length_mm")
                    if obj.sofablend_needle_shape == "CURVED":
                        dimensions.prop(obj, "sofablend_needle_curve_radius_mm")
            elif obj is not None and (BLADE_TAG in obj or MELTER_TAG in obj):
                header, cutter = layout.panel("sofablend_cutter_settings")
                header.label(text=obj.name)
                if cutter is not None:
                    cutter.prop(obj, "sofablend_cutter_enabled", toggle=True)
                    if MELTER_TAG in obj:
                        cutter.prop(obj, "sofablend_sphere_radius_mm")
            if current is None:
                header, add = layout.panel("sofablend_add_tools", default_closed=obj is not None and any(
                    tag in obj for tag in (SPHERE_TAG, CAPSULE_TAG, PLANE_TAG, GRASPER_TAG, NEEDLE_TAG, BLADE_TAG, MELTER_TAG)
                ))
                header.label(text="Add Tools", icon="ADD")
                if add is not None:
                    add.operator("sofablend.sphere", icon="MESH_UVSPHERE")
                    add.operator("sofablend.add_collider", text="Add Capsule Collider").kind = "CAPSULE"
                    add.operator("sofablend.add_collider", text="Add Plane Collider", icon="MESH_PLANE").kind = "PLANE"
                    add.separator()
                    add.operator("sofablend.grasper")
                    add.operator("sofablend.needle")
                    add.operator("sofablend.add_cutter", text="Add Blade").kind = "BLADE"
                    add.operator("sofablend.add_cutter", text="Add Melting Sphere").kind = "MELTER"
        elif settings.tab == "TIMELINE":
            draw_timeline(layout, context, current)
        else:
            draw_physics_settings(layout, settings, current is None)


CLASSES = (
    SOFABLEND_OT_play, SOFABLEND_OT_pause, SOFABLEND_OT_stop, SOFABLEND_OT_demo,
    SOFABLEND_OT_sphere, SOFABLEND_OT_grasper, SOFABLEND_OT_tissue_tool, SOFABLEND_OT_add_cutter,
    SOFABLEND_OT_upgrade_grasper, SOFABLEND_OT_refined_cut, SOFABLEND_OT_add_collider, SOFABLEND_OT_needle,
    stitch.SOFABLEND_OT_stitch,
    timeline.SOFABLEND_OT_bake_timeline, timeline.SOFABLEND_OT_remove_timeline_cache,
    timeline.SOFABLEND_OT_collect_timeline_caches, *recording.CLASSES,
    SOFABLEND_OT_add_body, SOFABLEND_OT_remove_body, SOFABLEND_OT_add_collection,
    SOFABLEND_OT_tetrahedralize, SOFABLEND_OT_import_gmsh, SOFABLEND_OT_check_runtime, SOFABLEND_OT_copy_failure,
    *FIXATION_CLASSES, SOFABLEND_UL_bodies, SOFABLEND_PT_main,
)
