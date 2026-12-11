# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the installed extension with a managed runtime and fresh preferences."""
import importlib
from pathlib import Path

import bpy
import numpy as np


def test():
    context = bpy.context
    name, = [name for name in context.preferences.addons.keys() if name.endswith(".sofablend")]
    addon = context.preferences.addons[name]
    props = importlib.import_module(f"{name}.props")
    runtime = importlib.import_module(f"{name}.runtime")
    session = importlib.import_module(f"{name}.session")
    scene_build = importlib.import_module(f"{name}.scene_build")

    assert addon.preferences.runtime_mode == "AUTO"
    python, root = runtime.managed_runtime_paths()
    assert Path(python).is_file() and Path(root).is_dir()
    assert props.backend_paths(context) == (python, root)
    assert bpy.ops.sofablend.check_runtime() == {"FINISHED"}

    context.scene.unit_settings.scale_length = 0.001
    assert bpy.ops.sofablend.demo() == {"FINISHED"}
    body = context.scene.sofablend.bodies[0]
    mesh = scene_build.body_mesh(body).data
    rest = scene_build.mesh_coordinates(mesh)
    assert bpy.ops.sofablend.play() == {"FINISHED"}
    try:
        for _ in range(18):
            assert session.tick() is not None, session.status
        sagged = scene_build.mesh_coordinates(mesh)
        assert np.isfinite(sagged).all() and (rest[:, 2] - sagged[:, 2]).max() > 0.1
    finally:
        assert bpy.ops.sofablend.stop() == {"FINISHED"}
    assert np.array_equal(rest, scene_build.mesh_coordinates(mesh))

    addon.preferences.runtime_mode = "CUSTOM"
    addon.preferences.sofa_python = python
    addon.preferences.sofa_root = root
    assert props.backend_paths(context) == (python, root)
    assert bpy.ops.sofablend.check_runtime() == {"FINISHED"}
    print("Clean install verified: Automatic discovery, runtime check, demo simulation, Stop, and Custom.")


if __name__ == "__main__":
    test()
