# SPDX-License-Identifier: GPL-3.0-or-later
import bpy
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
    ("DEBUG", "Debug", "Simulation status and timing", 2),
    ("TIMELINE", "Timeline", "Record live cuts or bake deformation to Blender's timeline", 4),
]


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
    rayleigh_mass: FloatProperty(name="Mass Damping", default=0.1, min=0.0, precision=4)
    rayleigh_stiffness: FloatProperty(name="Stiffness Damping", default=0.005, min=0.0, precision=4)
    collision_enabled: BoolProperty(name="Enable Collisions", default=True)
    self_collision: BoolProperty(name="Self Collision", default=False)
    graspable: BoolProperty(name="Graspable", default=True)
    cuttable: BoolProperty(name="Cuttable", default=False,
                           description="Allow cutting and melting during Play")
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
    contact_offset_mm: FloatProperty(name="Contact Offset (mm)", min=0, default=0, precision=3)


class SofaSettings(bpy.types.PropertyGroup):
    bodies: CollectionProperty(type=SofaBody)
    active_body: IntProperty(default=0, min=0)
    tab: EnumProperty(items=TAB_ITEMS, default="SIM")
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
        name="Time Step (s)", default=0.006, min=0.0001, max=0.05, precision=4,
        description="Simulated time per physics step. Smaller steps resolve fast contacts more finely",
    )
    substeps: IntProperty(
        name="Steps per Update", default=2, min=1, max=64,
        description="Physics steps between viewport updates. Smaller batches give Blender more frequent updates",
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
    alarm_distance_mm: FloatProperty(
        name="Alarm Distance (mm)", default=0.5, min=0, precision=3,
        description="Distance at which SOFA starts checking for potential contacts",
    )
    contact_distance_mm: FloatProperty(
        name="Contact Distance (mm)", default=0.1, min=0, precision=3,
        description="Target separation between contacting collision surfaces before body offsets",
    )
    gravity: FloatVectorProperty(name="Gravity (m/s²)", default=(0, 0, -9.81), size=3)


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
