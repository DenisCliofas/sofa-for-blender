# SPDX-License-Identifier: GPL-3.0-or-later
import numpy as np


TET_FACES = np.array([[1, 2, 3], [0, 3, 2], [0, 1, 3], [0, 2, 1]])
TET_EDGES = np.array([[0, 1], [0, 2], [0, 3], [1, 2], [1, 3], [2, 3]])


def boundary_triangles(tets):
    faces = tets[:, TET_FACES].reshape(-1, 3)
    _, first, counts = np.unique(np.sort(faces, axis=1), axis=0, return_index=True, return_counts=True)
    if np.any(counts > 2):
        raise ValueError("The tetrahedral mesh has a face shared by more than two tetrahedra")
    return faces[first[counts == 1]]


def cell_bounds(cells):
    return cells.min(axis=1), cells.max(axis=1)


def candidates(bounds, lower, upper):
    minimum, maximum = bounds
    return np.flatnonzero(np.all((maximum >= lower) & (minimum <= upper), axis=1))


def triangle_hits(cells, bounds, triangle):
    ids = candidates(bounds, triangle.min(axis=0), triangle.max(axis=0))
    if not len(ids):
        return ids
    edges = np.roll(triangle, -1, axis=0) - triangle
    normal = np.cross(edges[0], edges[1])
    if not np.any(normal):
        return ids[:0]
    tets = cells[ids] - triangle[0]
    faces = tets[:, TET_FACES]
    tet_normals = np.cross(faces[:, :, 1] - faces[:, :, 0], faces[:, :, 2] - faces[:, :, 0])
    tet_edges = tets[:, TET_EDGES[:, 1]] - tets[:, TET_EDGES[:, 0]]
    cross_axes = np.cross(tet_edges[:, :, None], edges[None, None]).reshape(-1, 18, 3)
    axes = np.concatenate((np.broadcast_to(normal, (len(ids), 1, 3)), tet_normals, cross_axes), axis=1)
    a = np.einsum("nvc,nac->nva", tets, axes)
    b = np.einsum("vc,nac->nva", triangle - triangle[0], axes)
    tolerance = 1e-10 * np.linalg.norm(axes, axis=2)
    overlap = (a.max(axis=1) + tolerance >= b.min(axis=1)) & (b.max(axis=1) + tolerance >= a.min(axis=1))
    return ids[overlap.all(axis=1)]


def sphere_hits(cells, bounds, center, radius):
    ids = candidates(bounds, center - radius, center + radius)
    if not len(ids):
        return ids
    tets = cells[ids] - center
    faces = tets[:, TET_FACES]
    a = faces[:, :, 0]
    ab, ac = faces[:, :, 1] - a, faces[:, :, 2] - a
    normal = np.cross(ab, ac)
    signed = np.einsum("nfc,nfc->nf", -a, normal)
    inside = ((signed <= 0).all(axis=1) | (signed >= 0).all(axis=1)) & np.any(signed != 0, axis=1)
    normal_squared = np.einsum("nfc,nfc->nf", normal, normal)
    # Orthogonal projection lies on the triangle when it is left of all three oriented edges.
    edges = np.roll(faces, -1, axis=2) - faces
    side = np.einsum("nfec,nfc->nfe", np.cross(edges, -faces), normal)
    on_face = np.all(side >= 0, axis=2) & (signed ** 2 <= radius ** 2 * normal_squared) & (normal_squared > 0)
    start = tets[:, TET_EDGES[:, 0]]
    edge = tets[:, TET_EDGES[:, 1]] - start
    squared = np.einsum("nec,nec->ne", edge, edge)
    numerator = np.einsum("nec,nec->ne", -start, edge)
    fraction = np.clip(np.divide(numerator, squared, out=np.zeros_like(numerator), where=squared > 0), 0, 1)
    closest = start + fraction[:, :, None] * edge
    on_edge = np.any(np.einsum("nec,nec->ne", closest, closest) <= radius ** 2, axis=1)
    return ids[inside | on_face.any(axis=1) | on_edge]
