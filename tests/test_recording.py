# SPDX-License-Identifier: GPL-3.0-or-later
from math import floor
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addons"))
import sofablend
from sofablend import session, timeline
from sofablend.scene_build import mesh_coordinates
from sofablend.tools import create_demo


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
    bpy.data.objects.remove(sphere, do_unlink=True)
    original = flap.data
    before = snapshot(original)
    render = bpy.data.objects.new("Mapped Tissue", original.copy())
    item = scene.sofablend.bodies[0]
    item.collection.objects.link(render)
    item.render_mesh = render
    render_original = render.data
    flap_name, render_name = flap.name, render.name
    filepath = str(directory / "recording.blend")
    context.preferences.filepaths.save_version = 0
    assert bpy.ops.wm.save_as_mainfile(filepath=filepath) == {"FINISHED"}

    assert bpy.ops.sofablend.record_live() == {"FINISHED"}
    current = session.active
    take = current.recording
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
    assert modifier.cache_file.filepath.startswith("//sofablend-cache/")
    assert timeline.cache_modifier(render).cache_file == modifier.cache_file
    for frame, expected in ((take.end, after), (take.start, before), (take.end, after)):
        scene.frame_set(frame)
        check(flap, expected)
    check(render, render_after)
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
    assert bpy.ops.wm.open_mainfile(filepath=filepath) == {"FINISHED"}
    bpy.context.scene.frame_set(take.end)
    check(bpy.data.objects[flap_name], after)
    check(bpy.data.objects[render_name], render_after)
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
