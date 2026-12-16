# SPDX-License-Identifier: GPL-3.0-or-later
from math import sqrt

import bpy
from bpy.app.handlers import persistent
from bpy.props import (
    BoolProperty, CollectionProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty,
    PointerProperty, StringProperty,
)

from .runtime import automatic_runtime_paths
from .scene_build import MELTER_TAG, SPHERE_TAG, body_contains_mesh, sphere_radius

ADDON_ID = __package__
TAB_ITEMS = [
    ("SIM", "Sim", "Bodies, tet meshes, and fixations", 0),
    ("PHYSICS", "Physics", "Scene time step, gravity, and contact solver settings", 3),
    ("TOOLS", "Tools", "Tissue interaction and quick tools", 1),
    ("TIMELINE", "Timeline", "Record live cuts or bake deformation to Blender's timeline", 4),
]

SETTINGS_VERSION = 2


@persistent
def migrate_settings(_=None):
    for scene in bpy.data.scenes:
        settings = scene.sofablend
        if (settings.get("settings_version", 1) < SETTINGS_VERSION and settings.bodies
                and not settings.is_property_set("solver_mode")):
            settings.solver_mode = "DIRECT"
            if not settings.is_property_set("dt"):
                settings.dt = 0.006
            if not settings.is_property_set("substeps"):
                settings.substeps = 2
        settings["settings_version"] = SETTINGS_VERSION
        if settings.get("tab") == 2:
            settings.show_debug = True
            settings.property_unset("tab")
        if ("alarm_distance_mm" in settings and "contact_distance_mm" not in settings
                and settings.alarm_distance_mm < settings.contact_distance_mm):
            # Keep older files that saved a small alarm distance valid with the new defaults.
            settings.contact_distance_mm = min(0.1, settings.alarm_distance_mm)


@persistent
def save_settings_version(_):
    for scene in bpy.data.scenes:
        scene.sofablend["settings_version"] = SETTINGS_VERSION


def update_debug(_settings, _context):
    from . import session

    session.redraw()


def simulation_mesh(body, obj):
    return body_contains_mesh(body, obj) and "tets" in obj and obj != body.render_mesh


def render_mesh(body, obj):
    return body_contains_mesh(body, obj) and obj != body.simulation_mesh


def get_sphere_radius_mm(obj):
    scene = bpy.context.scene
    if scene is None or (SPHERE_TAG not in obj and MELTER_TAG not in obj):
        return 0.0
    try:
        return sphere_radius(obj, scene.unit_settings.scale_length) * 1000
    except ValueError:
        return 0.0


def set_sphere_radius_mm(obj, radius):
    bpy.context.view_layer.update()
    old_radius = get_sphere_radius_mm(obj)
    if old_radius > 0:
        obj.scale *= radius / old_radius


class SofaBody(bpy.types.PropertyGroup):
    collection: PointerProperty(
        name="Collection Scope", type=bpy.types.Collection,
        description="Optional collection scope. Leave empty to use the object's assigned meshes",
    )
    kind: EnumProperty(items=[
        ("SOFT", "Soft Body", "Tetrahedral FEM body", 0),
        ("RIGID", "Rigid Body", "Kinematic mesh colliders driven by Blender transforms", 2),
        ("IGNORE", "Ignored", "Leave this body out of the simulation", 1),
    ], default="SOFT")
    simulation_mesh: PointerProperty(name="Tet Mesh", type=bpy.types.Object, poll=simulation_mesh)
    render_mesh: PointerProperty(name="Render Mesh", type=bpy.types.Object, poll=render_mesh)
    tet_edge: FloatProperty(
        name="Target Edge (%)", default=15, min=2, max=50,
        description="Ideal tetrahedral edge length as a percentage of the source bounding-box diagonal",
    )
    young_modulus: FloatProperty(name="Young's Modulus (Pa)", default=5000.0, min=1.0)
    poisson_ratio: FloatProperty(name="Poisson Ratio", default=0.35, min=0.0, max=0.49)
    density: FloatProperty(name="Density (kg/m³)", default=1000.0, min=1.0)
    rayleigh_mass: FloatProperty(name="Rayleigh Mass", default=0.1, min=0.0, precision=4,
                                 description="EulerImplicitSolver rayleighMass, the mass-proportional damping coefficient")
    rayleigh_stiffness: FloatProperty(
        name="Rayleigh Stiffness", default=0.045, min=0.0, precision=4,
        description="EulerImplicitSolver rayleighStiffness. Damps elastic oscillations and slows recovery",
    )
    collision_enabled: BoolProperty(name="Enable Collisions", default=True)
    self_collision: BoolProperty(name="Self Collision", default=False)
    graspable: BoolProperty(name="Graspable", default=True)
    cuttable: BoolProperty(name="Cuttable", default=False,
                           description="Allow cutting and melting during Play")
    cut_material: PointerProperty(
        name="Cut Surface Material", type=bpy.types.Material,
        description="Material for newly exposed tissue. Leave empty for the default cut interior",
    )
    puncturable: BoolProperty(name="Puncturable", default=False,
                              description="Allow a needle tip to create puncture points on this body")
    puncture_angle: FloatProperty(
        name="Puncture Tolerance", subtype="ANGLE", default=1.0471975512, min=0.01745329, max=1.5533430343,
        description="Largest angle away from the tissue surface normal that allows puncture",
    )
    puncture_stiffness: FloatProperty(
        name="Needle Grip (N/m)", default=6, min=0.1, soft_max=60,
        description="How strongly puncture points follow sideways needle movement",
    )
    contact_offset_mm: FloatProperty(
        name="Contact Offset (mm)", min=0, default=0, precision=3,
        description="CollisionModel contactDistance for this body, added to the scene contact distance",
    )


class SofaSettings(bpy.types.PropertyGroup):
    bodies: CollectionProperty(type=SofaBody)
    active_body: IntProperty(default=0, min=0)
    tab: EnumProperty(items=TAB_ITEMS, default="SIM")
    show_debug: BoolProperty(
        name="Debug", description="Show simulation diagnostics and needle punctures across all SOFA tabs",
        update=update_debug,
    )
    timeline_cache_directory: StringProperty(
        name="Cache Directory", subtype="DIR_PATH",
        description="Folder for native Blender mesh caches. Leave empty to use sofablend-cache beside the saved Blender file",
    )
    record_tool_motion: BoolProperty(
        name="Record Tool Motion",
        description="Save moving tools as editable actions. Tools with existing Blender animation are skipped",
    )
    attachment_name: StringProperty(name="Attachment Name", default="Seam", maxlen=48)
    tissue_mode: EnumProperty(name="Tissue Mode", items=[
        ("GRAB", "Grab", "Pull nearby tet vertices in the view plane"),
        ("POKE", "Poke", "Press the surface with a sphere"),
        ("CUT", "Cut", "Drag a stroke to cut to the selected radius depth"),
    ], default="GRAB")
    tissue_cut_method: EnumProperty(name="Cut Method", items=[
        ("REMOVE", "Remove Tetrahedra", "Remove the tetrahedra that the stroke intersects"),
        ("REFINED", "Refined (MeshRefinement)", "Subdivide the tissue along a straight cut during Play"),
    ], default="REMOVE")
    tissue_radius_mm: FloatProperty(name="Radius (mm)", default=3, min=0.1, soft_max=25, precision=2)
    grasp_stiffness: FloatProperty(name="Grip Stiffness (N/m)", default=12, min=0.1, soft_max=100)
    dt: FloatProperty(
        name="Time Step (s)", default=0.03, min=0.0001, max=0.05, precision=4,
        description="Simulated time per physics step. Smaller steps resolve fast contacts more finely",
    )
    substeps: IntProperty(
        name="Steps per Update", default=1, min=1, max=64,
        description="Physics steps between viewport updates. Smaller batches give Blender more frequent updates",
    )
    solver_mode: EnumProperty(name="Solver", items=[
        ("DIRECT", "Sparse LDL + Friction Contact", "SparseLDLSolver with FrictionContactConstraint and support for attachments", 0),
        ("ITERATIVE", "CG + Friction Contact", "CGLinearSolver with FrictionContactConstraint and UncoupledConstraintCorrection", 1),
        ("PENALTY", "CG + Penalty Contact", "CGLinearSolver with PenalityContactForceField, as in SofaUnity Liver Cut", 2),
    ], default="PENALTY")
    penalty_stiffness: FloatProperty(
        default=100.0, min=0.0, max=1e14, options={"HIDDEN"},
    )
    contact_stiffness: FloatProperty(
        name="Contact Stiffness", default=10.0, min=0.0, max=1e7, soft_max=10000.0,
        description="SOFA CollisionModel contactStiffness per model. SOFA combines the two values when building a penalty contact",
        # Older .blend files store the product of two equal model coefficients.
        get=lambda settings: sqrt(settings.penalty_stiffness),
        set=lambda settings, value: setattr(settings, "penalty_stiffness", value * value),
    )
    contact_iterations: IntProperty(
        name="Max Iterations", default=200, min=1, max=2000,
        description="Maximum solver iterations per physics step. Lower values can make contacts less accurate",
    )
    contact_tolerance_exponent: IntProperty(
        name="Tolerance (10^n)", default=-8, min=-12, max=-2,
        description="Stop iterating when the solver error reaches this threshold. For example, -8 means 1e-8",
    )
    friction: FloatProperty(
        name="Contact Friction", default=0.8, min=0, soft_max=1,
        description="Friction coefficient for all contacts in the scene",
    )
    preview_friction: FloatProperty(
        name="Contact Friction", default=0.3, min=0, soft_max=1,
        description="FrictionContactConstraint mu for CG + Friction Contact",
    )
    alarm_distance_mm: FloatProperty(
        name="Alarm Distance (mm)", default=0.8, min=0, precision=3,
        description="MinProximityIntersection alarmDistance, the search distance for potential contacts",
        get=lambda settings: settings.get("alarm_distance_mm", 0.5 if settings.solver_mode == "DIRECT" else 0.8),
        set=lambda settings, value: settings.__setitem__("alarm_distance_mm", value),
    )
    contact_distance_mm: FloatProperty(
        name="Contact Distance (mm)", default=0.5, min=0, precision=3,
        description="MinProximityIntersection contactDistance, the target separation before collider offsets",
        get=lambda settings: settings.get("contact_distance_mm", 0.1 if settings.solver_mode == "DIRECT" else 0.5),
        set=lambda settings, value: settings.__setitem__("contact_distance_mm", value),
    )
    gravity: FloatVectorProperty(name="Gravity (m/s²)", default=(0, 0, -9.8), size=3)


class SofaPreferences(bpy.types.AddonPreferences):
    bl_idname = ADDON_ID
    runtime_mode_choice: IntProperty(default=-1, min=-1, max=1, options={"HIDDEN"})

    def get_runtime_mode(self):
        # Preserve paths saved before the runtime selector was introduced.
        if self.runtime_mode_choice == -1:
            return int(bool(self.sofa_python or self.sofa_root))
        return self.runtime_mode_choice

    def set_runtime_mode(self, value):
        self.runtime_mode_choice = value

    runtime_mode: EnumProperty(
        name="SOFA Runtime",
        items=[
            ("AUTO", "Automatic", "Find the runtime installed by the setup script, or use developer paths", 0),
            ("CUSTOM", "Custom", "Choose a Python executable and an extracted SOFA folder", 1),
        ],
        get=get_runtime_mode,
        set=set_runtime_mode,
    )
    sofa_python: StringProperty(name="SOFA Python Executable", subtype="FILE_PATH")
    sofa_root: StringProperty(name="SOFA Folder", subtype="DIR_PATH")
    detected_python: StringProperty(
        name="SOFA Python Executable", subtype="FILE_PATH",
        get=lambda self: automatic_runtime_paths()[0],
    )
    detected_root: StringProperty(
        name="SOFA Folder", subtype="DIR_PATH",
        get=lambda self: automatic_runtime_paths()[1],
    )

    def draw(self, context):
        layout = self.layout
        layout.label(text="SOFA Runtime")
        layout.row(align=True).prop(self, "runtime_mode", expand=True)
        automatic = self.runtime_mode == "AUTO"
        paths = layout.column()
        paths.enabled = not automatic
        paths.prop(self, "detected_python" if automatic else "sofa_python")
        paths.prop(self, "detected_root" if automatic else "sofa_root")
        if automatic and not (self.detected_python and self.detected_root):
            layout.label(text="SOFA runtime incomplete", icon="INFO")
            layout.operator("wm.url_open", text="Runtime Setup Guide", icon="HELP").url = (
                "https://github.com/DenisCliofas/sofa-for-blender#install-on-windows"
            )
        layout.operator("sofablend.check_runtime")


def backend_paths(context):
    addon = context.preferences.addons.get(ADDON_ID)
    if addon and addon.preferences.runtime_mode == "CUSTOM":
        paths = addon.preferences.sofa_python, addon.preferences.sofa_root
    else:
        paths = automatic_runtime_paths()
    return tuple(bpy.path.abspath(path) for path in paths)


CLASSES = (SofaBody, SofaSettings, SofaPreferences)
