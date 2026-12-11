# SPDX-License-Identifier: GPL-3.0-or-later
import bpy
import numpy as np

from .backend import Backend
from .frames import object_to_sofa, sofa_to_object
from .props import backend_paths
from .scene_build import (
    body_contains_mesh, boundary_triangles, collection_meshes, mesh_coordinates, mesh_triangles, tetrahedra,
    validate_writable_mesh, world_matrix,
)


def source_mesh(body):
    objects = [obj for obj in collection_meshes(body) if "tets" not in obj]
    source = body.render_mesh
    if source is None and len(objects) == 1:
        source = objects[0]
    if not body_contains_mesh(body, source) or "tets" in source:
        raise ValueError("Choose a render mesh to use as the tetrahedralization source")
    validate_writable_mesh(source)
    return source


def check_closed_surface(vertices, faces):
    if not len(faces) or not np.isfinite(vertices).all():
        raise ValueError("The source needs a closed surface with finite coordinates")
    segments = faces[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2)
    _, inverse, counts = np.unique(
        np.sort(segments, axis=1), axis=0, return_inverse=True, return_counts=True,
    )
    directions = np.where(segments[:, 0] < segments[:, 1], 1, -1)
    winding = np.bincount(inverse.reshape(-1), weights=directions)
    corners = vertices[faces]
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    if np.any(counts != 2) or np.any(winding) or np.any(np.linalg.norm(normals, axis=1) == 0):
        raise ValueError("Tetrahedralization needs a watertight, consistently oriented mesh with no degenerate faces")


def generate_tet_mesh(context, body):
    source = source_mesh(body)
    if source.name not in context.view_layer.objects:
        raise ValueError("Enable the render mesh in the current view layer")
    collection = mesh_output_collection(context, body.collection, source)
    context.view_layer.update()
    scale = context.scene.unit_settings.scale_length
    matrix = world_matrix(source)
    if matrix.determinant() == 0:
        raise ValueError("The render mesh has a singular transform")
    vertices = object_to_sofa(mesh_coordinates(source.data), matrix, scale)
    faces = mesh_triangles(source.data)
    check_closed_surface(vertices, faces)
    if matrix.determinant() < 0:
        faces = faces[:, ::-1]
    backend = Backend(*backend_paths(context))
    try:
        positions, tets = backend.tetrahedralize(vertices.tolist(), faces.tolist(), body.tet_edge / 100)
    finally:
        backend.stop()
    proxy, count = create_tet_mesh(
        context, collection, f"{source.name} Tets", positions / scale, tets, render=source,
    )
    body.render_mesh = source
    body.simulation_mesh = proxy
    return proxy, count


def visible_collections(layer):
    if layer.exclude or layer.hide_viewport or layer.collection.hide_viewport:
        return
    yield layer.collection
    for child in layer.children:
        yield from visible_collections(child)


def mesh_output_collection(context, collection, source):
    enabled = set(visible_collections(context.view_layer.layer_collection))
    if collection is not None:
        candidates = [collection]
    elif source is not None:
        candidates = list(source.users_collection)
    else:
        candidates = [context.collection, context.scene.collection]

    eligible = [item for item in candidates if item in enabled and item.is_editable]
    if context.collection in eligible:
        return context.collection
    if eligible:
        return eligible[0]
    raise ValueError("Enable an editable collection for the tet mesh in the current view layer")


def create_tet_mesh(context, collection, name, world_vertices, indices, *, render=None, regions=None):
    if render is not None:
        matrix = world_matrix(render)
        if matrix.determinant() == 0:
            raise ValueError("The render mesh has a singular transform")
        local = sofa_to_object(world_vertices, matrix, 1.0).astype(np.float32)
        tets, _ = tetrahedra(indices, object_to_sofa(local, matrix, 1.0))
    else:
        local = np.asarray(world_vertices, dtype=np.float32)
        tets, _ = tetrahedra(indices, local)
    boundary = boundary_triangles(tets)
    if render is not None and matrix.determinant() < 0:
        boundary = boundary[:, ::-1]

    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(local.tolist(), [], boundary.tolist())
    mesh.update()
    proxy = bpy.data.objects.new(mesh.name, mesh)
    proxy["tets"] = tets.ravel().tolist()
    if regions:
        proxy["gmsh_physical_regions"] = regions
    collection.objects.link(proxy)
    if render is not None:
        proxy.parent = render
        proxy.hide_render = True
        context.view_layer.update()
        proxy.hide_set(True, view_layer=context.view_layer)
    return proxy, len(tets)
