# SPDX-License-Identifier: GPL-3.0-or-later
from collections import defaultdict
from dataclasses import dataclass

import numpy as np
from mathutils import Vector

from .frames import object_to_sofa
from .topology import boundary_triangles

SPHERE_TAG = "sofablend_sphere_radius"
CAPSULE_TAG = "sofablend_capsule"
PLANE_TAG = "sofablend_plane"
NEEDLE_TAG = "sofablend_needle"
GRASPER_TAG = "sofablend_grasper"
JAW_TAG = "sofablend_grasper_jaw"
ARM_TAG = "sofablend_grasper_arm"
BLADE_TAG = "sofablend_blade"
MELTER_TAG = "sofablend_melter"
QUICK_TOOL_TAGS = (SPHERE_TAG, CAPSULE_TAG, PLANE_TAG, NEEDLE_TAG, BLADE_TAG, MELTER_TAG, JAW_TAG, ARM_TAG)
FIXATION_PREFIX = "FIX_"
ATTACHMENT_PREFIX = "ATTACH_"


def tet_children(render):
    return [obj for obj in render.children if obj.type == "MESH" and "tets" in obj] if render else []


def body_contains_mesh(body, obj):
    if obj is None or obj.type != "MESH" or any(tag in obj for tag in QUICK_TOOL_TAGS):
        return False
    objects = body.collection.all_objects if body.collection is not None else body.id_data.objects
    return obj.name in objects


def body_mesh(body, *, allow_edit=False):
    render = body.render_mesh
    obj = body.simulation_mesh
    if obj is None:
        children = [mesh for mesh in tet_children(render) if body_contains_mesh(body, mesh)]
        matches = children or [mesh for mesh in collection_meshes(body) if "tets" in mesh and mesh != render]
        if not matches:
            raise ValueError("Generate Tet Mesh to prepare this body")
        if len(matches) > 1:
            raise ValueError("Several tet meshes found. Choose one in Advanced Mesh Setup")
        obj = matches[0]
    if not body_contains_mesh(body, obj) or "tets" not in obj:
        raise ValueError("Choose a tet mesh within the body's scene or assigned collection")
    validate_writable_mesh(obj, allow_edit=allow_edit)
    if render is not None:
        if not body_contains_mesh(body, render) or render == obj:
            raise ValueError("Choose a separate render mesh within the body's scene or assigned collection")
        validate_writable_mesh(render)
    return obj


def collection_meshes(body):
    if body.collection is None:
        return []
    return [
        obj for obj in body.collection.all_objects
        if body_contains_mesh(body, obj)
    ]


def rigid_meshes(body):
    if body.collection is not None:
        objects = collection_meshes(body)
    else:
        obj = body.render_mesh or body.simulation_mesh
        objects = [obj] if body_contains_mesh(body, obj) else []
    if not objects:
        raise ValueError("Choose a mesh collider or a collection of mesh colliders")
    if any(obj.mode != "OBJECT" or not obj.data.polygons for obj in objects):
        raise ValueError("Each rigid mesh needs faces and must be in Object Mode")
    return objects


def validate_writable_mesh(obj, *, allow_edit=False):
    valid_mode = obj.mode == "OBJECT" or (allow_edit and obj.mode == "EDIT")
    if not valid_mode or not obj.data.is_editable or obj.data.users != 1 or obj.data.shape_keys:
        raise ValueError(f"{obj.name} needs Object Mode and a single-user mesh without shape keys")
    if not obj.data.vertices:
        raise ValueError(f"{obj.name} has no vertices")


def uses_smooth_shading(mesh):
    return mesh.has_custom_normals or any(face.use_smooth for face in mesh.polygons)


def mesh_coordinates(mesh):
    coordinates = np.empty((len(mesh.vertices), 3), dtype=np.float32)
    mesh.vertices.foreach_get("co", coordinates.ravel())
    return coordinates


def mesh_triangles(mesh):
    mesh.calc_loop_triangles()
    triangles = np.empty((len(mesh.loop_triangles), 3), dtype=np.int32)
    mesh.loop_triangles.foreach_get("vertices", triangles.ravel())
    return triangles


def world_matrix(obj, depsgraph=None):
    if obj.hide_viewport and obj.parent and obj.parent_type == "OBJECT":
        return world_matrix(obj.parent, depsgraph) @ obj.matrix_parent_inverse @ obj.matrix_basis
    evaluated = obj.evaluated_get(depsgraph) if depsgraph is not None else obj
    return evaluated.matrix_world.copy()


def tetrahedra(indices, vertices):
    indices = np.asarray(indices)
    if (not indices.size or indices.ndim > 2 or indices.size % 4
            or (indices.ndim == 2 and indices.shape[1] != 4)
            or not np.issubdtype(indices.dtype, np.integer)):
        raise ValueError("tets must contain integer vertex indices in groups of four")
    tets = indices.astype(np.int64).reshape(-1, 4)
    if np.any(tets < 0) or np.any(tets >= len(vertices)):
        raise ValueError("tets contains an out-of-range vertex index")
    used = np.unique(tets)
    if len(used) != len(vertices):
        raise ValueError("Every simulation vertex must belong to a tetrahedron")
    corners = vertices[tets]
    edges = corners[:, 1:] - corners[:, :1]
    determinants = np.linalg.det(edges)
    tolerance = np.finfo(float).eps * np.linalg.norm(edges, axis=2).prod(axis=1) * 16
    if not np.isfinite(determinants).all() or np.any(np.abs(determinants) <= tolerance):
        raise ValueError("tets contains a degenerate tetrahedron")
    reverse = determinants < 0
    tets[reverse, :2] = tets[reverse, :2][:, ::-1]
    if len(np.unique(np.sort(tets, axis=1), axis=0)) != len(tets):
        raise ValueError("tets contains a duplicate tetrahedron")
    return tets, np.abs(determinants).sum() / 6


@dataclass
class BodyMesh:
    obj: object
    mesh: object
    rest: np.ndarray
    matrix: object
    basis: object

    @classmethod
    def capture(cls, obj, depsgraph=None):
        return cls(obj, obj.data, mesh_coordinates(obj.data), world_matrix(obj, depsgraph), obj.matrix_basis.copy())

    def write(self, positions):
        self.mesh.vertices.foreach_set("co", np.ascontiguousarray(positions, dtype=np.float32).ravel())
        self.mesh.update()


def sphere_center(obj, scale, depsgraph=None):
    return [coordinate * scale for coordinate in world_matrix(obj, depsgraph).translation]


def sphere_radius(obj, scale, depsgraph=None):
    axes = np.asarray(world_matrix(obj, depsgraph).to_scale())
    radii = np.ptp(np.asarray(obj.bound_box), axis=0) * axes * (0.5 * scale)
    if not np.allclose(radii, radii[0], rtol=1e-5, atol=0):
        raise ValueError(f"{obj.name}: keep sphere colliders uniformly sized on all axes")
    radius = float(radii[0])
    if not np.isfinite(radius) or radius <= 0:
        raise ValueError(f"{obj.name}: sphere radius must be positive and finite")
    return radius


def rigid_pose(matrix, scale):
    rotation = matrix.to_quaternion().normalized()
    return [*(coordinate * scale for coordinate in matrix.translation),
            rotation.x, rotation.y, rotation.z, rotation.w]


def plane_pose(obj, scale, depsgraph=None):
    matrix = world_matrix(obj, depsgraph)
    normal = matrix.to_3x3().inverted_safe().transposed() @ Vector((0, 0, 1))
    return [list(matrix.translation * scale), list(normal.normalized())]


def collider_material(body):
    return {"contact_offset": body.contact_offset_mm * 0.001}


def fixation_groups(obj):
    return {group.index for group in obj.vertex_groups if group.name.startswith(FIXATION_PREFIX)}


def fixed_vertex_indices(obj):
    groups = fixation_groups(obj)
    if not groups:
        return []
    return [
        vertex.index for vertex in obj.data.vertices
        if any(group.group in groups and group.weight > 0 for group in vertex.groups)
    ]


def attachment_groups(obj):
    names = {
        group.index: group.name.removeprefix(ATTACHMENT_PREFIX)
        for group in obj.vertex_groups if group.name.startswith(ATTACHMENT_PREFIX)
    }
    points = defaultdict(list)
    if names:
        for vertex in obj.data.vertices:
            for weight in vertex.groups:
                if weight.weight > 0 and weight.group in names:
                    points[names[weight.group]].append(vertex.index)
    return points


def attachment_spec(groups):
    attachments = []
    for name, endpoints in groups.items():
        if not name or len(endpoints) != 2:
            raise ValueError(f"Attachment '{name}' needs a matching named group on exactly two soft bodies")
        (source, first), (target, second) = endpoints
        if len(first) != len(second):
            raise ValueError(f"Attachment '{name}' needs the same number of selected vertices on both bodies")
        attachments.append({"name": name, "source": source, "target": target, "first": first, "second": second})
    return attachments


def soft_spec(body, obj, scale, depsgraph=None):
    simulation = BodyMesh.capture(obj, depsgraph)
    vertices = object_to_sofa(simulation.rest, simulation.matrix, scale)
    tets, volume = tetrahedra(obj["tets"], vertices)
    boundary = boundary_triangles(tets)
    spec = {
        **collider_material(body),
        "mesh_name": obj.name,
        "render_name": body.render_mesh.name if body.render_mesh else "",
        "vertices": vertices.tolist(),
        "tets": tets.tolist(),
        "boundary": boundary.tolist(),
        "collision": body.collision_enabled,
        "graspable": body.graspable,
        "cuttable": body.cuttable,
        "puncturable": body.puncturable,
        "puncture_cosine": float(np.cos(body.puncture_angle)),
        "puncture_stiffness": body.puncture_stiffness,
        "self_collision": body.self_collision,
        "fixed": fixed_vertex_indices(obj),
        "mass": volume * body.density,
        "density": body.density,
        "young_modulus": body.young_modulus,
        "poisson_ratio": body.poisson_ratio,
        "rayleigh_mass": body.rayleigh_mass,
        "rayleigh_stiffness": body.rayleigh_stiffness,
        "render_vertices": [],
    }
    meshes = [simulation]
    if body.render_mesh is not None:
        render = BodyMesh.capture(body.render_mesh, depsgraph)
        if abs(render.matrix.determinant()) == 0:
            raise ValueError(f"{render.obj.name} has a singular transform")
        spec["render_vertices"] = object_to_sofa(render.rest, render.matrix, scale).tolist()
        meshes.append(render)
    return spec, meshes


def rigid_spec(obj, scale, contact_offset, depsgraph=None):
    matrix = world_matrix(obj, depsgraph)
    vertices = object_to_sofa(mesh_coordinates(obj.data), matrix, scale)
    triangles = mesh_triangles(obj.data)
    if matrix.determinant() < 0:
        triangles = triangles[:, ::-1]
    edges = vertices[triangles[:, 1:]] - vertices[triangles[:, :1]]
    normals = np.cross(edges[:, 0], edges[:, 1])
    if not np.isfinite(vertices).all() or np.any(np.linalg.norm(normals, axis=1) == 0):
        raise ValueError(f"{obj.name} has non-finite coordinates or degenerate triangles")
    return {
        "contact_offset": contact_offset,
        "vertices": vertices.tolist(), "triangles": triangles.tolist(),
        "pose": rigid_pose(matrix, scale),
    }


def build_scene(scene, depsgraph=None):
    settings = scene.sofablend
    if settings.contact_distance_mm > settings.alarm_distance_mm:
        raise ValueError("In Physics → Contact, set Contact Distance at or below Alarm Distance")
    scale = scene.unit_settings.scale_length
    spec = {
        "dt": settings.dt,
        "gravity": list(settings.gravity),
        "solver_mode": settings.solver_mode,
        "contact_stiffness": settings.contact_stiffness,
        "contact_iterations": settings.contact_iterations,
        "contact_tolerance": 10.0 ** settings.contact_tolerance_exponent,
        "friction": settings.preview_friction if settings.solver_mode == "ITERATIVE" else settings.friction,
        "alarm_distance": settings.alarm_distance_mm * 0.001,
        "contact_distance": settings.contact_distance_mm * 0.001,
        "bodies": [],
        "spheres": [],
        "rigids": [],
    }
    meshes = []
    rigids = []
    assigned = set()
    attachment_sources = defaultdict(list)
    for body in settings.bodies:
        if body.kind == "IGNORE":
            continue
        label = body.render_mesh or body.simulation_mesh or body.collection
        try:
            if body.kind == "SOFT":
                obj = body_mesh(body)
                body_spec, outputs = soft_spec(body, obj, scale, depsgraph)
                objects = [output.obj for output in outputs]
                index = len(spec["bodies"])
                for name, points in attachment_groups(obj).items():
                    attachment_sources[name].append((index, points))
                spec["bodies"].append(body_spec)
                meshes.extend(outputs)
            else:
                objects = rigid_meshes(body) if body.collision_enabled else []
                for obj in objects:
                    spec["rigids"].append(rigid_spec(obj, scale, body.contact_offset_mm * 0.001, depsgraph))
                    rigids.append((obj, obj.matrix_basis.copy()))
            for obj in objects:
                if obj.name not in scene.objects:
                    raise ValueError(f"{obj.name} must belong to the current scene")
                if obj in assigned:
                    raise ValueError(f"{obj.name} is already assigned to another body")
                assigned.add(obj)
        except (TypeError, ValueError) as error:
            raise ValueError(f"{label.name if label is not None else 'Body'}: {error}") from error

    spheres = []
    for obj in scene.objects:
        if CAPSULE_TAG in obj:
            spec["rigids"].append(rigid_spec(obj, scale, obj.sofablend_sphere_contact_offset_mm * 0.001, depsgraph))
            rigids.append((obj, obj.matrix_basis.copy()))
        if SPHERE_TAG in obj:
            spec["spheres"].append({
                "center": sphere_center(obj, scale, depsgraph),
                "radius": sphere_radius(obj, scale, depsgraph),
                "contact_offset": obj.sofablend_sphere_contact_offset_mm * 0.001,
            })
            spheres.append((obj, obj.matrix_basis.copy()))
    if not meshes:
        raise ValueError("Add a soft body in Sim before playing")
    spec["attachments"] = attachment_spec(attachment_sources)
    if settings.solver_mode != "DIRECT" and spec["attachments"]:
        raise ValueError("Choose Sparse LDL + Friction Contact in Physics → Solver to simulate body attachments")
    return spec, meshes, spheres, rigids
