# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path

import bpy
import numpy as np

from .backend import Backend
from .props import backend_paths
from .scene_build import body_contains_mesh, validate_writable_mesh
from .tetrahedralize import create_tet_mesh, mesh_output_collection

UNIT_METRES = {"MM": 0.001, "CM": 0.01, "M": 1.0}


def import_gmsh_mesh(context, filepath, units, destination):
    path = Path(bpy.path.abspath(filepath)).resolve()
    if path.suffix.lower() != ".msh" or not path.is_file():
        raise ValueError("Choose an existing Gmsh .msh file")

    scene = context.scene
    settings = scene.sofablend
    body = render = collection = None
    if destination == "ACTIVE":
        if settings.active_body >= len(settings.bodies):
            raise ValueError("Select a Soft Body in Sim before assigning an imported tet mesh")
        body = settings.bodies[settings.active_body]
        if body.kind != "SOFT":
            raise ValueError("Select a Soft Body in Sim")
        collection = body.collection
        render = body.render_mesh
        if render is not None:
            if not body_contains_mesh(body, render) or render.name not in context.view_layer.objects:
                raise ValueError("Enable a render mesh from this body in the current view layer")
            validate_writable_mesh(render)
    source = render or (body.simulation_mesh if body is not None else None)
    collection = mesh_output_collection(context, collection, source)

    backend = Backend(*backend_paths(context))
    try:
        data = backend.import_gmsh(path)
    finally:
        backend.stop()

    context.view_layer.update()
    factor = UNIT_METRES[units] / scene.unit_settings.scale_length if units != "SCENE" else 1.0
    world_vertices = np.asarray(data["vertices"], dtype=np.float64) * factor
    proxy, count = create_tet_mesh(
        context, collection, f"{path.stem} Tets", world_vertices, data["tets"],
        render=render, regions=data["regions"],
    )
    if body is None:
        body = settings.bodies.add()
        settings.active_body = len(settings.bodies) - 1
    body.simulation_mesh = proxy
    return count, len(data["regions"])
