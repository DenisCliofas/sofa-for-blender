# SPDX-License-Identifier: GPL-3.0-or-later
from math import floor
from pathlib import Path
from shutil import copytree
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addons"))
import sofablend
from sofablend import session, timeline
from sofablend.scene_build import mesh_coordinates
from sofablend.tools import create_demo, create_sphere


def snapshot(mesh):
    return mesh_coordinates(mesh), [tuple(face.vertices) for face in mesh.polygons]


def check(obj, expected):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    points, faces = snapshot(obj.evaluated_get(depsgraph).data)
    assert faces == expected[1], (len(faces), len(expected[1]))
    assert np.allclose(points, expected[0], atol=1e-4), np.max(abs(points - expected[0]))


def test(directory):
    context = bpy.context
    scene = context.scene
    scene.unit_settings.scale_length = 0.001
    scene.frame_start, scene.frame_end = 1, 12
    scene.render.fps, scene.render.fps_base = 30, 1.001
    scene.frame_set(11)
    flap, sphere = create_demo(scene)
    animated = create_sphere(scene, (100, 0, 15))
    animated.keyframe_insert("location", frame=11)
    original_action = animated.animation_data.action
    sphere_name = sphere.name
    scene.sofablend.record_tool_motion = True
    scene.sofablend.timeline_cache_directory = str(directory / "external")
    original = flap.data
    before = snapshot(original)
    render = bpy.data.objects.new("Mapped Tissue", original.copy())
    item = scene.sofablend.bodies[0]
    item.collection.objects.link(render)
    item.render_mesh = render
    render_original = render.data
    flap_name, render_name = flap.name, render.name
    project = directory / "project"
    project.mkdir()
    filepath = str(project / "recording.blend")
    context.preferences.filepaths.save_version = 0
    assert bpy.ops.wm.save_as_mainfile(filepath=filepath) == {"FINISHED"}

    assert bpy.ops.sofablend.record_live() == {"FINISHED"}
    current = session.active
    take = current.recording
    sphere.location.z = 15
    sphere.rotation_euler.y = 0.3
    assert session.live_tick() is not None and current.pending_step is not None
    sphere.location.z = 20
    deadline = monotonic() + 5
    while current.pending_step is not None:
        assert monotonic() < deadline and session.live_tick() is not None, session.status
        sleep(0.004)
    motion_frame = take.frame
    for _ in range(5):
        current.step()
    uncut = snapshot(flap.data)
    uncut_frame = take.frame
    current.interaction.queue_cut(
        0, [[(-.004, -.013, .0045), (-.004, -.013, -.0015)],
            [(-.004, .013, .0045), (-.004, .013, -.0015)]],
    )
    current.step()
    assert current.removed_tets and flap.data != original and render.data != render_original
    for _ in range(4):
        current.step()
    after = snapshot(flap.data)
    render_after = snapshot(render.data)
    assert len(before[1]) != len(after[1])
    assert session.live_tick() is not None and current.pending_step is not None
    assert bpy.ops.sofablend.stop() == {"FINISHED"}
    assert session.active is None and scene.frame_current == take.start and scene.frame_end >= take.end
    assert flap.data == original and render.data == render_original
    assert np.array_equal(mesh_coordinates(original), before[0])
    modifier = timeline.cache_modifier(flap)
    assert modifier.type == "MESH_SEQUENCE_CACHE"
    assert bpy.ops.sofablend.collect_timeline_caches() == {"FINISHED"}
    assert modifier.cache_file.filepath.startswith("//sofablend-cache/")
    assert timeline.cache_modifier(render).cache_file == modifier.cache_file
    assert bpy.ops.sofablend.collect_timeline_caches() == {"FINISHED"}
    assert len(list((project / "sofablend-cache").rglob("*.usda"))) == 1
    assert animated.animation_data.action == original_action
    scene.frame_set(floor(motion_frame), subframe=motion_frame % 1)
    assert np.isclose(sphere.location.z, 15, atol=1e-4)
    assert np.isclose(sphere.rotation_euler.y, 0.3, atol=1e-4)
    for frame, expected in ((take.end, after), (take.start, before), (take.end, after)):
        scene.frame_set(frame)
        check(flap, expected)
    check(render, render_after)
    assert np.isclose(sphere.location.z, 20, atol=1e-4)
    scene.frame_set(floor(uncut_frame), subframe=uncut_frame % 1)
    check(flap, uncut)
    scene.frame_set(take.end)

    # An interrupted retake preserves the previous timeline cache.
    assert bpy.ops.sofablend.record_live() == {"FINISHED"}
    cancelled = session.active.recording
    assert not modifier.show_viewport
    session.active.step()
    assert bpy.ops.sofablend.cancel_recording() == {"FINISHED"}
    assert not cancelled.folder.exists() and modifier.show_viewport and take.path.is_file()
    check(flap, after)

    assert bpy.ops.wm.save_as_mainfile(filepath=filepath) == {"FINISHED"}
    relocated = directory / "relocated"
    copytree(project, relocated)
    assert bpy.ops.wm.open_mainfile(filepath=str(relocated / "recording.blend")) == {"FINISHED"}
    bpy.context.scene.frame_set(take.end)
    check(bpy.data.objects[flap_name], after)
    check(bpy.data.objects[render_name], render_after)
    assert np.isclose(bpy.data.objects[sphere_name].location.z, 20, atol=1e-4)
    collected = timeline.cache_modifier(bpy.data.objects[flap_name]).cache_file
    assert Path(bpy.path.abspath(collected.filepath)).resolve().is_relative_to(relocated.resolve())
    assert bpy.ops.sofablend.remove_timeline_cache() == {"FINISHED"}
    assert timeline.cache_modifier(bpy.data.objects[flap_name]) is None and take.path.is_file()
    print(f"Recorded and replayed {len(before[1])} → {len(after[1])} faces on frames {take.start}–{take.end}.")


if __name__ == "__main__":
    sofablend.register()
    try:
        with TemporaryDirectory(prefix="sofablend-recording-test-") as directory:
            test(Path(directory))
    finally:
        sofablend.unregister()
