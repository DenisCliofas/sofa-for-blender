# SPDX-License-Identifier: GPL-3.0-or-later
"""Save a cut recording under RC 1 and replay it after upgrading the installed extension."""
from importlib import import_module
from pathlib import Path
import sys

import bpy
import numpy as np


def evaluated_mesh(obj):
    return obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data


def create_project(path, session, scene_build):
    path.parent.mkdir(parents=True, exist_ok=True)
    context = bpy.context
    scene = context.scene
    scene.unit_settings.scale_length = 0.001
    assert bpy.ops.sofablend.demo() == {"FINISHED"}
    flap = scene_build.body_mesh(scene.sofablend.bodies[0])
    assert bpy.ops.wm.save_as_mainfile(filepath=str(path)) == {"FINISHED"}
    assert bpy.ops.sofablend.record_live() == {"FINISHED"}
    current = session.active
    for _ in range(6):
        current.step()
    first_face_count = len(flap.data.polygons)
    current.interaction.queue_cut(0, [
        [(-.004, -.013, .0045), (-.004, -.013, -.0015)],
        [(-.004, .013, .0045), (-.004, .013, -.0015)],
    ])
    for _ in range(5):
        current.step()
    assert current.removed_tets > 0 and len(flap.data.polygons) != first_face_count
    end = current.recording.end
    assert bpy.ops.sofablend.stop() == {"FINISHED"}
    assert bpy.ops.sofablend.collect_timeline_caches() == {"FINISHED"}
    scene.frame_set(end)
    mesh = evaluated_mesh(flap)
    scene["upgrade_body"] = flap.name
    scene["upgrade_frame"] = end
    scene["upgrade_faces"] = len(mesh.polygons)
    np.save(path.with_suffix(".npy"), scene_build.mesh_coordinates(mesh))
    assert bpy.ops.wm.save_as_mainfile(filepath=str(path)) == {"FINISHED"}
    print(f"Saved RC 1 cut cache with {len(mesh.polygons)} faces at frame {end}.")


def check_project(path, session, scene_build, timeline):
    assert bpy.ops.wm.open_mainfile(filepath=str(path)) == {"FINISHED"}
    scene = bpy.context.scene
    settings = scene.sofablend
    assert settings.solver_mode == "DIRECT" and np.isclose(settings.dt, .006) and settings.substeps == 2
    flap = bpy.data.objects[scene["upgrade_body"]]
    cache = timeline.cache_modifier(flap).cache_file
    assert cache.filepath.replace("\\", "/").startswith("//sofablend-cache/"), cache.filepath
    resolved_cache = Path(bpy.path.abspath(cache.filepath)).resolve()
    assert resolved_cache.is_relative_to(path.parent / "sofablend-cache") and resolved_cache.is_file()
    scene.frame_set(scene["upgrade_frame"])
    mesh = evaluated_mesh(flap)
    assert len(mesh.polygons) == scene["upgrade_faces"]
    assert np.allclose(scene_build.mesh_coordinates(mesh), np.load(path.with_suffix(".npy")), atol=1e-5)
    assert bpy.ops.sofablend.play() == {"FINISHED"}
    try:
        for _ in range(4):
            assert session.tick() is not None, session.status
    finally:
        assert bpy.ops.sofablend.stop() == {"FINISHED"}
    assert timeline.cache_modifier(flap).cache_file == cache
    print("RC 1 project reopened with its physics settings and cut cache, and played in the upgraded extension.")


if __name__ == "__main__":
    phase, filename = sys.argv[sys.argv.index("--") + 1:]
    path = Path(filename).resolve()
    addon, = [name for name in bpy.context.preferences.addons.keys() if name.endswith(".sofablend")]
    session = import_module(f"{addon}.session")
    scene_build = import_module(f"{addon}.scene_build")
    if phase == "create":
        create_project(path, session, scene_build)
    else:
        assert phase == "check"
        check_project(path, session, scene_build, import_module(f"{addon}.timeline"))
