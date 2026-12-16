# SPDX-License-Identifier: GPL-3.0-or-later
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import barycentric_transform, closest_point_on_tri

from .frames import object_to_sofa, sofa_to_object
from .rest_textures import texture_space, write_attribute, write_texture_coordinates
from .scene_build import mesh_coordinates

REST_POSITION = "sofa_rest_position"
REST_NORMAL = "sofa_rest_normal"


def interior_material(material):
    if material is not None:
        return material
    name = "SOFA Cut Interior"
    material = bpy.data.materials.get(name)
    if material is None:
        material = bpy.data.materials.new(name)
        material.diffuse_color = (0.42, 0.075, 0.055, 1)
        material.use_nodes = True
        shader = next(node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
        shader.inputs["Base Color"].default_value = material.diffuse_color
        shader.inputs["Roughness"].default_value = 0.48
    return material


class OriginalBoundary:
    def __init__(self, vertices, faces):
        self.tree = BVHTree.FromPolygons(vertices, faces, all_triangles=True)
        self.tolerance = max(float(np.ptp(vertices, axis=0).max()) * 1e-5, 1e-8)

    def cut_faces(self, rest, faces):
        cut = np.ones(len(faces), dtype=bool)
        for index, corners in enumerate(rest[faces]):
            center = corners.mean(axis=0)
            # A refined exterior face may have new IDs but still lies on the original boundary.
            if self.tree.find_nearest(center, self.tolerance)[0] is not None:
                cut[index] = any(self.tree.find_nearest(point, self.tolerance)[0] is None for point in corners)
        return cut


class CutAppearance:
    def __init__(self, obj, mesh, matrix, scale, *, rest_vertices=None, projection_space=None):
        mesh.calc_loop_triangles()
        self.matrix, self.scale = matrix, scale
        self.projection_space = texture_space(mesh) if projection_space is None else projection_space
        if rest_vertices is None:
            rest_vertices = mesh_coordinates(mesh)
        self.points = [Vector(point) for point in object_to_sofa(rest_vertices, matrix, scale)]
        self.triangles = [(tuple(tri.vertices), tuple(tri.loops), tri.polygon_index) for tri in mesh.loop_triangles]
        self.surface = BVHTree.FromPolygons(self.points, [tri[0] for tri in self.triangles], all_triangles=True)
        self.materials = [slot.material for slot in obj.material_slots]
        self.polygons = [(face.material_index, face.use_smooth) for face in mesh.polygons]
        self.uvs = {layer.name: [Vector((*uv.vector, 0)) for uv in layer.uv] for layer in mesh.uv_layers}
        self.active_uv = mesh.uv_layers.active.name if mesh.uv_layers.active else None
        self.render_uv = next((layer.name for layer in mesh.uv_layers if layer.active_render), None)
        positions = np.asarray(self.points)
        self.uv_origin = positions.min(axis=0)
        self.uv_scale = max(float(np.ptp(positions, axis=0).max()), 1e-8)

    def apply(self, mesh, rest, faces, is_cut, material):
        if not len(mesh.materials):
            for item in self.materials:
                mesh.materials.append(item)
        cut_slot = 0
        if is_cut.any():
            material = interior_material(material)
            if not len(mesh.materials):
                mesh.materials.append(None)
            cut_slot = next((i for i, item in enumerate(mesh.materials) if item == material), len(mesh.materials))
            if cut_slot == len(mesh.materials):
                mesh.materials.append(material)

        material_indices = np.zeros(len(faces), dtype=np.int32)
        smooth = np.ones(len(faces), dtype=bool)
        maps = self.uvs or ({"UVMap": None} if is_cut.any() else {})
        uv_values = {name: np.zeros((len(faces), 3, 2), dtype=np.float32) for name in maps}
        for i, corners in enumerate(rest[faces]):
            center = corners.mean(axis=0)
            if is_cut[i]:
                material_indices[i] = cut_slot
                normal = np.cross(corners[1] - corners[0], corners[2] - corners[0])
                axes = [axis for axis in range(3) if axis != abs(normal).argmax()]
                coords = ((corners - self.uv_origin) / self.uv_scale)[:, axes]
                for values in uv_values.values():
                    values[i] = coords
                continue
            _, _, triangle, _ = self.surface.find_nearest(center)
            if triangle is None:
                continue
            material_indices[i], smooth[i] = self.polygons[self.triangles[triangle][2]]
            if not self.uvs:
                continue
            for j, corner in enumerate(corners):
                # Bias the lookup into this face to choose the correct side of a UV seam.
                _, _, triangle, _ = self.surface.find_nearest(corner + (center - corner) * 1e-4)
                ids, loops, _ = self.triangles[triangle]
                points = [self.points[index] for index in ids]
                point = closest_point_on_tri(Vector(corner), *points)
                for name, uvs in self.uvs.items():
                    uv = barycentric_transform(point, *points, *(uvs[index] for index in loops))
                    uv_values[name][i, j] = uv.xy

        mesh.polygons.foreach_set("material_index", material_indices)
        mesh.polygons.foreach_set("use_smooth", smooth)
        # Split normals at the exterior/interior seam, with smooth normals within each cut wall.
        edge_regions = {}
        for face, cut in zip(faces, is_cut, strict=True):
            region = 2 if cut else 1
            for i in range(3):
                key = tuple(sorted((int(face[i]), int(face[(i + 1) % 3]))))
                edge_regions[key] = edge_regions.get(key, 0) | region
        sharp = [edge_regions.get(edge.key) == 3 for edge in mesh.edges]
        mesh.edges.foreach_set("use_edge_sharp", sharp)
        for name, values in uv_values.items():
            layer = mesh.uv_layers.get(name) or mesh.uv_layers.new(name=name, do_init=False)
            layer.uv.foreach_set("vector", values.ravel())
        if self.active_uv:
            mesh.uv_layers.active = mesh.uv_layers[self.active_uv]
        if self.render_uv:
            mesh.uv_layers[self.render_uv].active_render = True
        write_texture_coordinates(mesh, sofa_to_object(rest, self.matrix, self.scale), self.projection_space)
        self.write_rest_attributes(mesh, rest, faces, is_cut, smooth)
        mesh.update()

    @staticmethod
    def write_rest_attributes(mesh, rest, faces, is_cut, smooth):
        write_attribute(mesh, REST_POSITION, rest)

        corners = rest[faces]
        normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        corner_normals = np.repeat(normals[:, None, :], 3, axis=1)
        # Accumulate separately across the cut rim, matching the live smoothing regions.
        for region in (is_cut, ~is_cut):
            selected = region & smooth
            vertex_normals = np.zeros_like(rest)
            np.add.at(vertex_normals, faces[selected].ravel(), np.repeat(normals[selected], 3, axis=0))
            corner_normals[selected] = vertex_normals[faces[selected]]
        length = np.linalg.norm(corner_normals, axis=2, keepdims=True)
        corner_normals /= np.where(length > 0, length, 1)
        write_attribute(mesh, REST_NORMAL, corner_normals, domain="CORNER")
