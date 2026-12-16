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
from sofablend.cut_appearance import REST_NORMAL, REST_POSITION
from sofablend.rest_textures import GROUP_KEY, REST_GENERATED, TEXTURE_BOUND
from sofablend.scene_build import mesh_coordinates
from sofablend.tools import create_demo, create_sphere


def snapshot(mesh):
    return mesh_coordinates(mesh), [tuple(face.vertices) for face in mesh.polygons]


def corner_vectors(mesh):
    vectors = np.empty(len(mesh.loops) * 3, dtype=np.float32)
    mesh.corner_normals.foreach_get("vector", vectors)
    return vectors.reshape(-1, 3)


def uv_coordinates(mesh):
    values = np.empty(len(mesh.loops) * 2, dtype=np.float32)
    mesh.uv_layers["UVMap"].uv.foreach_get("vector", values)
    return values.reshape(-1, 2)


def vectors(mesh, name):
    attribute = mesh.attributes[name]
    values = np.empty(len(attribute.data) * 3, dtype=np.float32)
    attribute.data.foreach_get("vector", values)
    return values.reshape(-1, 3)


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
    render_original.shade_smooth()
    exterior = bpy.data.materials.new("Liver Exterior")
    interior = bpy.data.materials.new("Liver Interior")
    exterior.use_nodes = interior.use_nodes = True
    shader = exterior.node_tree
    coord = shader.nodes.new("ShaderNodeTexCoord")
    noise = shader.nodes.new("ShaderNodeTexNoise")
    shader.links.new(coord.outputs["Generated"], noise.inputs["Vector"])
    image = interior.node_tree.nodes.new("ShaderNodeTexImage")
    image.projection = "BOX"
    item.cut_material = interior
    render_original.materials.append(exterior)
    uv = render_original.uv_layers.new(name="UVMap")
    for loop in render_original.loops:
        point = render_original.vertices[loop.vertex_index].co
        uv.uv[loop.index].vector = (0.5 + point.x * 0.02, 0.5 + point.y * 0.02)
    original_uv = uv_coordinates(render_original)
    flap_name, render_name = flap.name, render.name
    project = directory / "project"
    project.mkdir()
    filepath = str(project / "recording.blend")
    context.preferences.filepaths.save_version = 0
    assert bpy.ops.wm.save_as_mainfile(filepath=filepath) == {"FINISHED"}

    assert bpy.ops.sofablend.record_live() == {"FINISHED"}
    current = session.active
    take = current.recording
    anchor = noise.inputs["Vector"].links[0].from_node
    assert anchor.node_tree[GROUP_KEY] == REST_GENERATED
    assert anchor.inputs["Original"].links[0].from_socket == coord.outputs["Generated"]
    assert image.inputs["Vector"].links[0].from_node.node_tree[GROUP_KEY] == REST_GENERATED
    generated_before = vectors(render.data, REST_GENERATED)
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
    assert np.array_equal(uv_coordinates(render.data), original_uv)
    assert np.array_equal(vectors(render.data, REST_GENERATED), generated_before)
    uncut_frame = take.frame
    current.interaction.queue_cut(
        0, [[(-.004, -.013, .0045), (-.004, -.013, -.0015)],
            [(-.004, .013, .0045), (-.004, .013, -.0015)]],
    )
    current.step()
    assert current.removed_tets and flap.data != original and render.data != render_original
    cut_points = mesh_coordinates(render.data)
    rest_positions = vectors(render.data, REST_POSITION)
    rest_normals = vectors(render.data, REST_NORMAL)
    generated_after = vectors(render.data, REST_GENERATED)
    assert np.ptp(rest_positions[:, 1]) > 0.015
    assert np.allclose(np.linalg.norm(rest_normals, axis=1), 1)
    for _ in range(4):
        current.step()
    assert not np.allclose(mesh_coordinates(render.data), cut_points)
    assert np.array_equal(vectors(render.data, REST_POSITION), rest_positions)
    assert np.array_equal(vectors(render.data, REST_NORMAL), rest_normals)
    assert np.array_equal(vectors(render.data, REST_GENERATED), generated_after)
    after = snapshot(flap.data)
    render_after = snapshot(render.data)
    assert any(not face.use_smooth for face in flap.data.polygons)
    assert all(face.use_smooth for face in flap.data.polygons if face.material_index == 1)
    assert all(face.use_smooth for face in render.data.polygons)
    assert list(render.data.materials) == [exterior, interior]
    render_materials_after = [face.material_index for face in render.data.polygons]
    assert set(render_materials_after) == {0, 1}
    render_uv_after = uv_coordinates(render.data)
    expected_uv = 0.5 + render_original.vertices[0].co.x * 0.02
    assert np.isfinite(render_uv_after).all() and np.any(np.isclose(render_uv_after[:, 0], expected_uv))
    assert any(edge.use_edge_sharp for edge in render.data.edges)
    render_normals_after = corner_vectors(render.data)
    assert len(before[1]) != len(after[1])
    assert session.live_tick() is not None and current.pending_step is not None
    assert bpy.ops.sofablend.stop() == {"FINISHED"}
    assert session.active is None and scene.frame_current == take.start and scene.frame_end >= take.end
    assert flap.data == original and render.data == render_original
    assert not any(value.value for value in render_original.attributes[TEXTURE_BOUND].data)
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
    evaluated_render = render.evaluated_get(context.evaluated_depsgraph_get()).data
    assert evaluated_render.has_custom_normals
    assert np.allclose(corner_vectors(evaluated_render), render_normals_after, atol=0.005)
    assert [face.material_index for face in evaluated_render.polygons] == render_materials_after
    assert np.allclose(uv_coordinates(evaluated_render), render_uv_after, atol=1e-6)
    assert np.allclose(vectors(evaluated_render, REST_POSITION), rest_positions, atol=1e-7)
    assert np.allclose(vectors(evaluated_render, REST_NORMAL), rest_normals, atol=1e-6)
    assert np.allclose(vectors(evaluated_render, REST_GENERATED), generated_after, atol=1e-7)
    assert all(value.value == 1 for value in evaluated_render.attributes[TEXTURE_BOUND].data)
    assert np.isclose(sphere.location.z, 20, atol=1e-4)
    scene.frame_set(floor(uncut_frame), subframe=uncut_frame % 1)
    check(flap, uncut)
    evaluated_render = render.evaluated_get(context.evaluated_depsgraph_get()).data
    assert np.allclose(vectors(evaluated_render, REST_GENERATED), generated_before, atol=1e-7)
    scene.frame_set(take.end)

    # An interrupted retake preserves the previous timeline cache.
    assert bpy.ops.sofablend.record_live() == {"FINISHED"}
    assert noise.inputs["Vector"].links[0].from_node == anchor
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
    relocated_render = bpy.data.objects[render_name].evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    assert np.allclose(corner_vectors(relocated_render), render_normals_after, atol=0.005)
    assert [face.material_index for face in relocated_render.polygons] == render_materials_after
    assert np.allclose(uv_coordinates(relocated_render), render_uv_after, atol=1e-6)
    assert np.allclose(vectors(relocated_render, REST_POSITION), rest_positions, atol=1e-7)
    assert np.allclose(vectors(relocated_render, REST_NORMAL), rest_normals, atol=1e-6)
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
