# SPDX-License-Identifier: GPL-3.0-or-later
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

import Sofa.Core
import Sofa.Simulation
import SofaRuntime

from topology import boundary_triangles


def load_cutter(plugin):
    SofaRuntime.importPlugin(plugin or "MeshRefinement")


def cut_plane(vertices, tets, plane, *, rest=None, velocity=None, tags=None):
    first, second, direction, depth = plane
    root = Sofa.Core.Node("refinedCutPreview")
    try:
        root.addObject("RequiredPlugin", pluginName=[
            "Sofa.Component.AnimationLoop", "Sofa.Component.StateContainer",
            "Sofa.Component.Topology.Container.Dynamic",
        ])
        root.addObject("DefaultAnimationLoop")
        body = root.addChild("tissue")
        topology = body.addObject("TetrahedronSetTopologyContainer", tetrahedra=tets.tolist())
        state = body.addObject("MechanicalObject", template="Vec3d", position=vertices.tolist(),
                               rest_position=(vertices if rest is None else rest).tolist())
        body.addObject("TetrahedronSetTopologyModifier")
        body.addObject("TetrahedronSetGeometryAlgorithms", template="Vec3d")
        try:
            cutter = body.addObject("TetrahedronCuttingController")
        except ValueError as error:
            raise ValueError("MeshRefinement's cutting controller is unavailable in this SOFA runtime") from error
        Sofa.Simulation.initRoot(root)
        if velocity is not None:
            state.velocity.value = velocity
        if tags is not None:
            state.free_velocity.value = tags
        cutter.cutPointA.value = list(first)
        cutter.cutPointB.value = list(second)
        cutter.cutDir.value = list(direction)
        cutter.cutDepth.value = float(depth)
        cutter.performCut.value = True
        Sofa.Simulation.animate(root, 0.006)
        points = state.position.array().copy()
        refined = np.asarray(topology.tetrahedra.value, dtype=int).reshape(-1, 4)
        rest_points = state.rest_position.array().copy()
        velocities = state.velocity.array().copy()
        vertex_tags = None if tags is None else state.free_velocity.array().copy()
    finally:
        Sofa.Simulation.unload(root)

    if not len(refined) or (len(points) == len(vertices) and len(refined) == len(tets)):
        raise ValueError("MeshRefinement did not cut this plane. Move the cut position and try again.")
    if not np.isfinite(points).all() or refined.min() < 0 or refined.max() >= len(points):
        raise ValueError("MeshRefinement returned invalid topology")
    return points, refined, rest_points, velocities, vertex_tags


def retained_indices(tags, count):
    ids = np.rint(tags[:, 0])
    expected = np.column_stack((ids, ids ** 2, ids ** 3))
    exact = (ids >= 1) & (ids <= count) & np.isclose(tags, expected, rtol=1e-12, atol=1e-8).all(axis=1)
    matches = np.flatnonzero(exact)
    old, first = np.unique(ids[matches].astype(int) - 1, return_index=True)
    return old, matches[first]


def validate_subdivision(tets, rest, points):
    if rest.shape != points.shape or not np.isfinite(rest).all():
        raise ValueError("MeshRefinement returned invalid rest positions")
    rest_cells, current_cells = rest[tets], points[tets]
    rest_edges = rest_cells[:, 1:] - rest_cells[:, :1]
    current_edges = current_cells[:, 1:] - current_cells[:, :1]
    rest_det = np.linalg.det(rest_edges)
    current_det = np.linalg.det(current_edges)
    tolerance = 64 * np.finfo(float).eps * np.linalg.norm(rest_edges, axis=2).prod(axis=1)
    if np.any(np.abs(rest_det) <= tolerance) or np.any(current_det * rest_det <= 0):
        raise ValueError("Refined cut would create collapsed or inverted tetrahedra. Shift the cut and try again.")
    _, counts = np.unique(np.sort(tets, axis=1), axis=0, return_counts=True)
    if np.any(counts > 1):
        raise ValueError("MeshRefinement returned duplicate tetrahedra")
    reverse = rest_det < 0
    tets[reverse, :2] = tets[reverse, :2][:, ::-1]
    return tets


def refined_cut(request):
    vertices = np.asarray(request["vertices"], dtype=float)
    tets = np.asarray(request["tets"], dtype=int)
    axis, fraction = request["axis"], request["fraction"]
    bounds = np.array([vertices.min(axis=0), vertices.max(axis=0)])
    span = bounds[1] - bounds[0]
    width_axis, depth_axis = sorted((i for i in range(3) if i != axis), key=lambda i: -span[i])
    margin = span * 0.025
    first = bounds[0] - margin
    first[axis] = bounds[0, axis] + span[axis] * fraction
    second = first.copy()
    second[width_axis] = bounds[1, width_axis] + margin[width_axis]
    direction = np.eye(3)[depth_axis]
    depth = span[depth_axis] + 2 * margin[depth_axis]
    load_cutter(request["plugin"])
    points, refined, _, _, _ = cut_plane(vertices, tets, (first, second, direction, depth))
    used, compact = np.unique(refined, return_inverse=True)
    points = points[used]
    refined = compact.reshape(-1, 4)
    boundary = boundary_triangles(refined)
    epsilon = span.max() * 1e-6
    cut_faces = np.all(np.abs(points[boundary, axis] - first[axis]) <= epsilon, axis=1)
    edge_a = np.repeat(refined[:, 0], 3)
    edge_b = refined[:, 1:].ravel()
    graph = coo_matrix((np.ones(len(edge_a), dtype=bool), (edge_a, edge_b)),
                       shape=(len(points), len(points))).tocsr()
    _, components = connected_components(graph, directed=False)
    lower = np.unique(components[points[:, axis] < first[axis] - epsilon])
    upper = np.unique(components[points[:, axis] > first[axis] + epsilon])
    separated = not np.intersect1d(lower, upper).size and bool(len(lower) and len(upper))
    rest_vertices = points.tolist()
    if separated:
        gap = span[axis] * request["gap"] * 0.5
        points[np.isin(components, lower), axis] -= gap
        points[np.isin(components, upper), axis] += gap
    return {"vertices": points.tolist(), "rest_vertices": rest_vertices, "tets": refined.tolist(),
            "cut_faces": cut_faces.tolist(),
            "separated": separated}
