# SPDX-License-Identifier: GPL-3.0-or-later
import bpy
import numpy as np

from .backend import Backend
from .fixations import active_soft_body
from .frames import object_to_sofa
from .props import backend_paths
from .runtime import meshrefinement_path
from .scene_build import body_mesh, mesh_coordinates, tetrahedra, world_matrix
from .tetrahedralize import create_tet_mesh


class SOFABLEND_OT_refined_cut(bpy.types.Operator):
    bl_idname = "sofablend.refined_cut"
    bl_label = "Preview Refined Cut"
    bl_description = "Make a separate tetrahedral mesh cut by InfinyTech3D MeshRefinement"
    bl_options = {"UNDO"}

    axis: bpy.props.EnumProperty(
        name="Plane Normal", items=[(axis, axis, f"Cut perpendicular to world {axis}") for axis in "XYZ"],
    )
    position: bpy.props.FloatProperty(
        name="Cut Position (%)", default=53, min=1, max=99,
        description="Position along the selected axis between the mesh's lowest and highest coordinate",
    )
    gap: bpy.props.FloatProperty(
        name="Preview Gap (%)", default=8, min=0, max=25,
        description="Separate disconnected halves by this percentage of the body's size along the cut axis",
    )

    @classmethod
    def poll(cls, context):
        from . import session

        return session.idle() and active_soft_body(context) is not None and context.mode == "OBJECT"

    def invoke(self, context, _event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        try:
            source = body_mesh(active_soft_body(context))
            context.view_layer.update()
            scale = context.scene.unit_settings.scale_length
            vertices = object_to_sofa(mesh_coordinates(source.data), world_matrix(source), scale)
            tets, _ = tetrahedra(source["tets"], vertices)
            plugin = meshrefinement_path()
            backend = Backend(*backend_paths(context))
            try:
                result = backend.refined_cut(vertices.tolist(), tets.tolist(), "XYZ".index(self.axis),
                                             self.position / 100, self.gap / 100, plugin)
            finally:
                backend.stop()
            preview, count = create_tet_mesh(
                context, context.scene.collection, f"{source.name} Refined Cut",
                np.asarray(result["vertices"]) / scale, result["tets"],
            )
        except (OSError, RuntimeError, ValueError) as error:
            self.report({"ERROR"}, str(error).splitlines()[0])
            return {"CANCELLED"}

        preview.location.x += float(np.ptp(vertices[:, 0])) * 1.25 / scale
        cut_faces = result["cut_faces"]
        if any(cut_faces):
            material = bpy.data.materials.get("SOFA Refined Cut Face")
            if material is None:
                material = bpy.data.materials.new("SOFA Refined Cut Face")
                material.diffuse_color = (0.76, 0.22, 0.18, 1)
            preview.data.materials.append(None)
            preview.data.materials.append(material)
            preview.data.polygons.foreach_set("material_index", np.asarray(cut_faces, dtype=np.int32))
            preview.data.update()
        for obj in context.selected_objects:
            obj.select_set(False)
        context.view_layer.objects.active = preview
        preview.select_set(True)
        if not result["separated"]:
            self.report({"WARNING"}, f"Refined to {count} tetrahedra. The cut left tissue connected.")
        else:
            self.report({"INFO"}, f"Refined from {len(tets)} to {count} tetrahedra")
        return {"FINISHED"}
