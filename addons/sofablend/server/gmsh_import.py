# SPDX-License-Identifier: GPL-3.0-or-later
from collections import defaultdict
from pathlib import Path

import numpy as np


def read_gmsh(path):
    path = Path(path)
    with path.open("rb") as file:
        if path.suffix.lower() != ".msh" or file.readline(32).strip() != b"$MeshFormat":
            raise ValueError("Choose a Gmsh .msh file with a MeshFormat header")
    try:
        import gmsh
    except (ImportError, OSError) as error:
        raise RuntimeError("Install the Gmsh Python SDK in the Python environment selected in Add-on Preferences") from error

    gmsh.initialize([], readConfigFiles=False, interruptible=False)
    try:
        gmsh.open(str(path))
        return volume_data(gmsh.model)
    finally:
        gmsh.finalize()


def volume_data(model):
    blocks = []
    memberships = defaultdict(list)
    count = 0
    for dimension, entity in model.getEntities(3):
        element_types, _, node_blocks = model.mesh.getElements(dimension, entity)
        for element_type, nodes in zip(element_types, node_blocks, strict=True):
            if element_type != 4:
                name, *_ = model.mesh.getElementProperties(element_type)
                raise ValueError(f"Unsupported volume elements ({name}). Export first-order tetrahedra from Gmsh")
            tets = nodes.reshape(-1, 4)
            blocks.append(tets)
            end = count + len(tets)
            for tag in model.getPhysicalGroupsForEntity(dimension, entity):
                memberships[int(tag)].append(np.arange(count, end, dtype=np.int64))
            count = end
    if not count:
        raise ValueError("The Gmsh file contains no tetrahedral volume elements")

    referenced, indices = np.unique(np.concatenate(blocks), return_inverse=True)
    node_tags, coordinates, _ = model.mesh.getNodes(returnParametricCoord=False)
    order = np.argsort(node_tags)
    sorted_tags = node_tags[order]
    locations = np.searchsorted(sorted_tags, referenced)
    if np.any(locations >= len(sorted_tags)) or not np.array_equal(sorted_tags[locations], referenced):
        raise ValueError("A tetrahedron references a node missing from the Gmsh file")
    vertices = coordinates.reshape(-1, 3)[order[locations]]
    if not np.isfinite(vertices).all():
        raise ValueError("The Gmsh file contains non-finite node coordinates")

    return {
        "vertices": vertices.tolist(),
        "tets": indices.reshape(-1, 4).tolist(),
        "regions": {
            str(tag): {"name": model.getPhysicalName(3, tag), "tets": np.concatenate(ranges).tolist()}
            for tag, ranges in sorted(memberships.items())
        },
    }
