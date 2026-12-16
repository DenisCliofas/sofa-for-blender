# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise manually assigned bodies, SOFA mapping, and fTetWild in Blender."""
from pathlib import Path
import sys

import bmesh
import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addons"))
import sofablend
from sofablend import session
from sofablend.frames import object_to_sofa
from sofablend.scene_build import (
    body_mesh, boundary_triangles, build_scene, fixed_vertex_indices, mesh_coordinates, rigid_meshes, tetrahedra,
)
from sofablend.tetrahedralize import check_closed_surface
from sofablend.tools import create_demo, new_collection


def add_box(collection, name, minimum, maximum):
    x0, y0, z0 = minimum
    x1, y1, z1 = maximum
    vertices = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
                (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    faces = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4),
             (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    return obj


def check_worker():
    log = session.active.backend.log.read_text(encoding="utf-8", errors="replace")
    assert "[ERROR]" not in log, log
    assert "[SceneCheckMissingRequiredPlugin]" not in log, log


def test_rigid_and_render():
    context = bpy.context
    scene = context.scene
    scene.unit_settings.scale_length = 0.001
    settings = scene.sofablend
    flap, sphere = create_demo(scene)
    bpy.data.objects.remove(sphere, do_unlink=True)
    soft = settings.bodies[0]
    soft.simulation_mesh = flap
    flap_rest = mesh_coordinates(flap.data)
    tets = np.asarray(flap["tets"]).reshape(-1, 4)
    centers = flap_rest[tets].mean(axis=1)
    near_center = tets[np.argsort(np.linalg.norm(centers - (0, 0, 3), axis=1))[:3]]
    offset = np.array([2, -1, 0.5])
    render_mesh = bpy.data.meshes.new("Mapped Output")
    render_mesh.from_pydata((flap_rest[near_center].mean(axis=1) - offset).tolist(), [], [(0, 1, 2)])
    render = bpy.data.objects.new("Mapped Output", render_mesh)
    soft.collection.objects.link(render)
    render.location = offset.tolist()
    soft.render_mesh = render
    render_rest = mesh_coordinates(render_mesh)

    rigid_collection = new_collection(scene, "Rigid Shapes")
    paddle = add_box(rigid_collection, "Paddle", (4.5, -4, -3.5), (6.5, 4, 3.5))
    paddle.location.z = 17.5
    guide = add_box(rigid_collection, "Guide", (-1, -1, -1), (1, 1, 1))
    guide.location.x = 30
    rigid = settings.bodies.add()
    rigid.collection, rigid.kind = rigid_collection, "RIGID"
    ignored = settings.bodies.add()
    ignored.kind = "IGNORE"
    paddle_rest = mesh_coordinates(paddle.data)
    context.view_layer.update()
    rest_basis = paddle.matrix_basis.copy()
    center_top = np.argmin(np.linalg.norm(flap_rest - (0, 0, 4), axis=1))
    results = []

    for enabled in (True, False):
        soft.collision_enabled = enabled
        assert bpy.ops.sofablend.play() == {"FINISHED"}
        try:
            for progress in np.linspace(0, 1, 21)[1:]:
                paddle.rotation_euler.y = progress * np.pi / 2
                assert session.tick() is not None, session.status
            assert session.active.contact_iterations == 0
            assert np.allclose(mesh_coordinates(render_mesh) + offset,
                               mesh_coordinates(flap.data)[near_center].mean(axis=1), atol=1e-5)
            peak = 0
            for progress in np.linspace(0, 1, 49)[1:]:
                paddle.location.z = 17.5 - progress * 8.5
                assert session.tick() is not None, session.status
                peak = max(peak, session.active.contact_iterations)
            deformed = mesh_coordinates(flap.data)
            assert np.allclose(mesh_coordinates(render_mesh) + offset,
                               deformed[near_center].mean(axis=1), atol=1e-5)
            assert np.array_equal(mesh_coordinates(paddle.data), paddle_rest)
            check_worker()
            results.append(deformed[center_top, 2])
            assert (peak > 0) == enabled, (enabled, peak, results)
        finally:
            assert bpy.ops.sofablend.stop() == {"FINISHED"}
        assert np.array_equal(mesh_coordinates(flap.data), flap_rest)
        assert np.array_equal(mesh_coordinates(render_mesh), render_rest)
        assert paddle.matrix_basis == rest_basis

    assert results[0] < results[1] - 0.6, results
    print(f"Flap center with and without rigid collision: {results[0]:.3f}, {results[1]:.3f} mm")


def test_tetrahedralization():
    context = bpy.context
    scene = context.scene
    scene.unit_settings.scale_length = 0.001
    settings = scene.sofablend
    for body in settings.bodies:
        body.kind = "IGNORE"
    collection = new_collection(scene, "Meshing Source")
    render = add_box(collection, "Surface", (-3, -3, 0), (3, 3, 4))
    render.location = (45, 3, 2)
    render.rotation_euler.z = 0.35
    render.scale = (1.1, 1.2, 0.9)
    rest = mesh_coordinates(render.data)
    try:
        check_closed_surface(rest, np.array([(0, 1, 2)]))
    except ValueError as error:
        assert "watertight" in str(error)
    else:
        raise AssertionError("An open triangle was accepted as a volume source")

    initial_body_count = len(settings.bodies)
    initial_collection_count = len(bpy.data.collections)
    context.view_layer.update()
    context.view_layer.objects.active = render
    render.select_set(True)
    assert bpy.ops.sofablend.add_body() == {"FINISHED"}
    render.select_set(False)
    assert bpy.ops.sofablend.tetrahedralize() == {"FINISHED"}
    assert len(settings.bodies) == initial_body_count + 1
    body = settings.bodies[settings.active_body]
    assert body.kind == "SOFT" and body.collection is None
    assert tuple(render.users_collection) == (collection,)
    assert len(bpy.data.collections) == initial_collection_count
    original_proxy = body.simulation_mesh
    assert original_proxy is not None and original_proxy.parent == render
    assert tuple(original_proxy.users_collection) == (collection,)

    body.tet_edge = 28
    body.collision_enabled = False
    assert bpy.ops.sofablend.tetrahedralize() == {"FINISHED"}
    assert len(settings.bodies) == initial_body_count + 1
    assert body.simulation_mesh != original_proxy
    proxy = body.simulation_mesh
    assert proxy is not None and proxy.parent == render
    assert proxy.hide_get(view_layer=context.view_layer)
    assert body.render_mesh == render
    assert np.array_equal(mesh_coordinates(render.data), rest)

    context.view_layer.update()
    spec, outputs, _, _ = build_scene(scene)
    scale = scene.unit_settings.scale_length
    proxy_rest = mesh_coordinates(proxy.data)
    world = object_to_sofa(proxy_rest, proxy.matrix_world, scale)
    tets, volume = tetrahedra(proxy["tets"], world)
    assert len(tets) > 0 and 0.97 * 144e-9 < volume / (1.1 * 1.2 * 0.9) < 1.03 * 144e-9
    assert [mesh.obj for mesh in outputs] == [proxy, render]
    assert not spec["bodies"][0]["collision"]

    assert bpy.ops.sofablend.play() == {"FINISHED"}
    try:
        for _ in range(8):
            assert session.tick() is not None, session.status
        assert np.mean(mesh_coordinates(render.data)[:, 2] - rest[:, 2]) < -1
        check_worker()
    finally:
        assert bpy.ops.sofablend.stop() == {"FINISHED"}
    assert np.array_equal(mesh_coordinates(proxy.data), proxy_rest)
    assert np.array_equal(mesh_coordinates(render.data), rest)


def test_self_collision():
    context = bpy.context
    scene = context.scene
    scene.unit_settings.scale_length = 0.001
    settings = scene.sofablend
    settings.dt, settings.substeps = 0.002, 2
    for body in settings.bodies:
        body.kind = "IGNORE"

    lower = [(-3, -3, 0), (3, -3, 0), (3, 3, 0), (-3, 3, 0),
             (-3, -3, 1), (3, -3, 1), (3, 3, 1), (-3, 3, 1)]
    upper = np.asarray(lower) * (0.6, 0.6, 0.8) + (0.3, 0.1, 1.8)
    vertices = np.vstack((lower, upper))
    box_tets = np.array([(0, 1, 2, 6), (0, 2, 3, 6), (0, 3, 7, 6),
                         (0, 7, 4, 6), (0, 4, 5, 6), (0, 5, 1, 6)])
    tets, _ = tetrahedra(np.vstack((box_tets, box_tets + 8)), vertices)
    collection = new_collection(scene, "Self Collision")
    mesh = bpy.data.meshes.new(collection.name)
    mesh.from_pydata(vertices.tolist(), [], boundary_triangles(tets).tolist())
    body_obj = bpy.data.objects.new(mesh.name, mesh)
    collection.objects.link(body_obj)
    body_obj["tets"] = tets.ravel().tolist()
    body_obj.vertex_groups.new(name="FIX_Base").add(list(range(8)), 1.0, "REPLACE")
    body = settings.bodies.add()
    body.collection = collection
    body.contact_offset_mm = 0.1
    heights = []
    for enabled in (True, False):
        body.self_collision = enabled
        assert bpy.ops.sofablend.play() == {"FINISHED"}
        try:
            peak = 0
            for _ in range(14):
                assert session.tick() is not None, session.status
                peak = max(peak, session.active.contact_iterations)
            assert (peak > 0) == enabled, (enabled, peak)
            heights.append(mesh_coordinates(mesh)[8:, 2].mean())
            check_worker()
        finally:
            assert bpy.ops.sofablend.stop() == {"FINISHED"}
    assert heights[0] > heights[1] + 0.4, heights
    print(f"Stacked islands with and without self-collision: {heights[0]:.3f}, {heights[1]:.3f} mm")


def test_body_assignment():
    context = bpy.context
    settings = context.scene.sofablend
    collection = new_collection(context.scene, "Selected Meshes")
    render = add_box(collection, "Selected Surface", (0, 0, 0), (1, 1, 1))
    sibling = add_box(collection, "Unrelated", (2, 2, 2), (3, 3, 3))
    tet_collection = new_collection(context.scene, "Tet Children")
    tet = add_box(tet_collection, "Selected Tets", (0, 0, 0), (1, 1, 1))
    tet["tets"] = [0, 1, 3, 4]
    tet.parent = render
    context.view_layer.update()
    context.view_layer.objects.active = render
    render.select_set(True)

    count = len(settings.bodies)
    initial_collection_count = len(bpy.data.collections)
    assert bpy.ops.sofablend.add_body() == {"FINISHED"}
    body = settings.bodies[settings.active_body]
    assert body.collection is None
    assert body.render_mesh == render and body.simulation_mesh == tet
    assert tuple(render.users_collection) == (collection,)
    assert tuple(tet.users_collection) == (tet_collection,)
    assert tuple(sibling.users_collection) == (collection,)
    assert len(bpy.data.collections) == initial_collection_count
    body.kind = "RIGID"
    assert rigid_meshes(body) == [render]
    body.kind = "SOFT"
    assert bpy.ops.sofablend.add_body() == {"FINISHED"}
    assert len(settings.bodies) == count + 1
    body.simulation_mesh = None
    assert body_mesh(body) == tet

    assembly = new_collection(context.scene, "Intact Collection")
    assembly_render = add_box(assembly, "Assembly Surface", (0, 0, 0), (1, 1, 1))
    assembly_tet = add_box(assembly, "Assembly Tets", (0, 0, 0), (1, 1, 1))
    assembly_tet["tets"] = [0, 1, 3, 4]
    assembly_tet.parent = assembly_render
    add_box(assembly, "Decoration", (2, 2, 2), (3, 3, 3))
    context.view_layer.update()
    context.view_layer.active_layer_collection = context.view_layer.layer_collection.children[assembly.name]
    assert bpy.ops.sofablend.add_collection() == {"FINISHED"}
    body = settings.bodies[settings.active_body]
    assert body.collection == assembly and body.render_mesh == assembly_render and body.simulation_mesh == assembly_tet
    print("Verified object and collection assignment with existing tet children.")


def test_fixations():
    context = bpy.context
    scene = context.scene
    settings = scene.sofablend
    for body in settings.bodies:
        body.kind = "IGNORE"
    collection = new_collection(scene, "Fixation Test")
    coordinates = [(0, 0, 0), (3, 0, 0), (0, 3, 0), (0, 0, 3)]
    mesh = bpy.data.meshes.new("Pin Test Tets")
    mesh.from_pydata(coordinates, [], [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)])
    tet = bpy.data.objects.new(mesh.name, mesh)
    tet["tets"] = [0, 1, 2, 3]
    collection.objects.link(tet)
    render = bpy.data.objects.new("Pin Test Surface", mesh.copy())
    collection.objects.link(render)
    tet.parent = render
    context.view_layer.update()
    tet.hide_set(True)
    context.view_layer.objects.active = render
    render.select_set(True)
    assert bpy.ops.sofablend.add_body() == {"FINISHED"}
    body = settings.bodies[settings.active_body]
    body.collision_enabled = False
    assert bpy.ops.sofablend.edit_pins() == {"FINISHED"}
    assert context.edit_object == tet and not tet.hide_get()
    assert not tet.vertex_groups
    geometry = bmesh.from_edit_mesh(tet.data)
    assert geometry.verts.layers.deform.active is None
    geometry.verts.ensure_lookup_table()
    geometry.verts[0].select_set(True)
    geometry.verts[1].select_set(True)
    assert bpy.ops.sofablend.set_pins() == {"FINISHED"}
    assert bpy.ops.sofablend.finish_pins() == {"FINISHED"}
    assert fixed_vertex_indices(tet) == [0, 1]
    tet.vertex_groups.new(name="FIX_Existing").add([0], 1, "REPLACE")
    retained = tet.vertex_groups.new(name="Other Weights")
    retained.add([0], 0.5, "REPLACE")
    assert bpy.ops.sofablend.edit_pins() == {"FINISHED"}
    geometry = bmesh.from_edit_mesh(tet.data)
    geometry.verts.ensure_lookup_table()
    geometry.verts[0].select_set(True)
    assert bpy.ops.sofablend.set_pins(unpin=True) == {"FINISHED"}
    assert bpy.ops.sofablend.finish_pins() == {"FINISHED"}
    assert tet.hide_get() and context.view_layer.objects.active == render
    assert fixed_vertex_indices(tet) == [1]
    assert retained.weight(0) == 0.5

    rest = mesh_coordinates(tet.data)
    assert bpy.ops.sofablend.play() == {"FINISHED"}
    try:
        for _ in range(12):
            assert session.tick() is not None, session.status
        moved = mesh_coordinates(tet.data)
        assert np.allclose(moved[1], rest[1], atol=1e-6)
        assert np.linalg.norm(moved[0] - rest[0]) > 0.01
    finally:
        assert bpy.ops.sofablend.stop() == {"FINISHED"}
    assert np.array_equal(mesh_coordinates(tet.data), rest)
    print("Verified pinning, unpinning, and fixed vertices under gravity.")


def test_body_attachment():
    context = bpy.context
    settings = context.scene.sofablend
    for body in settings.bodies:
        body.kind = "IGNORE"
    collection = new_collection(context.scene, "Paired Bodies")
    mesh = bpy.data.meshes.new("Attachment Tets")
    mesh.from_pydata([(0, 0, 0), (4, 0, 0), (0, 4, 0), (0, 0, 4)], [],
                     [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)])
    first = bpy.data.objects.new("First Body", mesh)
    second = bpy.data.objects.new("Second Body", mesh.copy())
    second.location.x = 0.5
    first.vertex_groups.new(name="FIX_Anchors").add([0, 1], 1, "REPLACE")
    for obj in (first, second):
        collection.objects.link(obj)
        obj["tets"] = [0, 1, 2, 3]
        context.view_layer.update()
        context.view_layer.objects.active = obj
        obj.select_set(True)
        assert bpy.ops.sofablend.add_body() == {"FINISHED"}
        settings.bodies[settings.active_body].collision_enabled = False
        assert bpy.ops.sofablend.edit_pins() == {"FINISHED"}
        geometry = bmesh.from_edit_mesh(obj.data)
        geometry.verts.ensure_lookup_table()
        geometry.verts[2].select_set(True)
        geometry.verts[3].select_set(True)
        assert bpy.ops.sofablend.set_pins(attachment=True) == {"FINISHED"}
        assert bpy.ops.sofablend.finish_pins() == {"FINISHED"}

    rest = mesh_coordinates(first.data)
    settings.solver_mode = "ITERATIVE"
    try:
        session.play(context, use_timer=False)
    except ValueError as error:
        assert "Choose Sparse LDL" in str(error)
    else:
        session.stop()
        raise AssertionError("CG + Friction Contact accepted a body attachment")
    settings.solver_mode = "DIRECT"
    gaps = []
    for attached in (True, False):
        if not attached:
            for obj in (first, second):
                obj.vertex_groups.remove(obj.vertex_groups["ATTACH_Seam"])
        assert bpy.ops.sofablend.play() == {"FINISHED"}
        try:
            for _ in range(18):
                assert session.tick() is not None, session.status
            a, b = mesh_coordinates(first.data), mesh_coordinates(second.data)
            expected = np.array([0.5, 0, 0])
            gaps.append(np.linalg.norm((b[2:] + second.location[:]) - a[2:] - expected, axis=1).max())
            assert np.allclose(a[:2], rest[:2], atol=1e-5)
            check_worker()
        finally:
            assert bpy.ops.sofablend.stop() == {"FINISHED"}
        assert np.array_equal(mesh_coordinates(first.data), rest)
        assert np.array_equal(mesh_coordinates(second.data), rest)
    assert gaps[0] < 0.01 and gaps[1] > 0.5, gaps
    print(f"Paired-vertex drift with and without attachment: {gaps[0]:.4f}, {gaps[1]:.4f} mm")


if __name__ == "__main__":
    sofablend.register()
    bpy.context.scene.sofablend.solver_mode = "DIRECT"
    bpy.context.scene.sofablend.dt, bpy.context.scene.sofablend.substeps = 0.006, 2
    try:
        test_rigid_and_render()
        test_tetrahedralization()
        test_self_collision()
        test_body_assignment()
        test_fixations()
        test_body_attachment()
    finally:
        sofablend.unregister()
