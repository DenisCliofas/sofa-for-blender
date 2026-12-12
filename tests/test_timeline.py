# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
from shutil import copytree
import struct
import sys
from tempfile import TemporaryDirectory

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addons"))
import sofablend
from sofablend import session, timeline
from sofablend.scene_build import mesh_coordinates
from sofablend.tools import create_demo


def evaluated_coordinates(obj):
    return mesh_coordinates(obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data)


def read_cache(path):
    with path.open("rb") as source:
        frames, vertices = struct.unpack(">ii", source.read(8))
        times = np.frombuffer(source.read(frames * 4), dtype=">f4")
        positions = np.frombuffer(source.read(), dtype=">f4").reshape(frames, vertices, 3)
    return times, positions


def test(directory):
    context = bpy.context
    scene = context.scene
    scene.unit_settings.scale_length = 0.001
    scene.frame_start, scene.frame_end = 5, 34
    scene.render.fps, scene.render.fps_base = 24, 1.001
    flap, sphere = create_demo(scene)
    rest = mesh_coordinates(flap.data)
    center = np.flatnonzero(np.all(np.isclose(rest, (0, 0, 4)), axis=1))[0]
    context.view_layer.objects.active = sphere
    sphere.select_set(True)
    assert bpy.ops.rigidbody.object_add(type="ACTIVE") == {"FINISHED"}
    world = scene.rigidbody_world
    world.point_cache.frame_start, world.point_cache.frame_end = scene.frame_start, scene.frame_end
    scene.frame_set(scene.frame_start)
    with context.temp_override(point_cache=world.point_cache):
        assert bpy.ops.ptcache.bake(bake=True) == {"FINISHED"}
    assert world.point_cache.is_baked
    scene.frame_set(scene.frame_end)
    collider_height = sphere.evaluated_get(context.evaluated_depsgraph_get()).matrix_world.translation.z
    assert 4 < collider_height < 7.5, collider_height

    project = directory / "project"
    project.mkdir()
    filepath = str(project / "timeline.blend")
    scene.sofablend.timeline_cache_directory = str(directory / "external")
    bpy.context.preferences.filepaths.save_version = 0
    assert bpy.ops.wm.save_as_mainfile(filepath=filepath) == {"FINISHED"}
    scene.frame_set(11, subframe=0.25)
    assert bpy.ops.sofablend.bake_timeline() == {"FINISHED"}
    assert (scene.frame_current, scene.frame_subframe) == (11, 0.25)
    modifier = timeline.cache_modifier(flap)
    path = Path(bpy.path.abspath(modifier.filepath))
    times, positions = read_cache(path)
    assert len(times) == 30
    assert np.isclose(times[-1], 29 * scene.render.fps_base / scene.render.fps)
    assert np.array_equal(positions[0], rest) and np.array_equal(mesh_coordinates(flap.data), rest)
    assert positions[-1, center, 2] < 3.0, (positions[-1, center, 2], collider_height)

    for frame in (34, 5, 20, 34):
        scene.frame_set(frame)
        assert np.allclose(evaluated_coordinates(flap), positions[frame - scene.frame_start])
    scene.frame_set(19, subframe=0.5)
    assert np.allclose(evaluated_coordinates(flap), (positions[14] + positions[15]) * 0.5)

    aborted = timeline.TimelineBake(context)
    aborted.advance(context)
    aborted.close()
    assert not aborted.folder.exists() and Path(bpy.path.abspath(timeline.cache_modifier(flap).filepath)) == path
    assert (scene.frame_current, scene.frame_subframe) == (19, 0.5)
    scene.frame_set(scene.frame_start)
    session.play(context, use_timer=False)
    try:
        assert not modifier.show_viewport
        assert session.tick() is not None, session.status
    finally:
        session.stop()
    assert modifier.show_viewport
    assert np.array_equal(mesh_coordinates(flap.data), rest)

    flap_name = flap.name
    assert bpy.ops.sofablend.collect_timeline_caches() == {"FINISHED"}
    assert modifier.filepath.startswith("//sofablend-cache/"), modifier.filepath
    assert bpy.ops.wm.save_as_mainfile(filepath=filepath) == {"FINISHED"}
    relocated = directory / "relocated"
    copytree(project, relocated)
    assert bpy.ops.wm.open_mainfile(filepath=str(relocated / "timeline.blend")) == {"FINISHED"}
    bpy.context.scene.frame_set(34)
    flap = bpy.data.objects[flap_name]
    assert Path(bpy.path.abspath(timeline.cache_modifier(flap).filepath)).resolve().is_relative_to(relocated.resolve())
    assert np.allclose(evaluated_coordinates(flap), positions[-1])
    print(f"Blender rigid body fell to {collider_height:.2f} mm. SOFA flap baked to a "
          f"center height of {positions[-1, center, 2]:.2f} mm across {len(times)} frames.")
    assert bpy.ops.sofablend.remove_timeline_cache() == {"FINISHED"}
    assert timeline.cache_modifier(flap) is None and path.is_file()


if __name__ == "__main__":
    sofablend.register()
    try:
        with TemporaryDirectory(prefix="sofablend-timeline-test-") as directory:
            test(Path(directory))
    finally:
        sofablend.unregister()
