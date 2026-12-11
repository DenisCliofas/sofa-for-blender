# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import bpy
import numpy as np

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent / "addons"))
import sofablend
from sofablend import session
from sofablend.scene_build import mesh_coordinates, tetrahedra


def assert_rejected(path, reason):
    settings = bpy.context.scene.sofablend
    initial = len(settings.bodies), len(bpy.data.objects), len(bpy.data.collections)
    try:
        bpy.ops.sofablend.import_gmsh(filepath=str(path))
    except RuntimeError as error:
        assert reason in str(error), error
    else:
        raise AssertionError(f"{path.name} was accepted")
    assert initial == (len(settings.bodies), len(bpy.data.objects), len(bpy.data.collections))


def test():
    fixture = TESTS / "fixtures" / "gmsh_tagged.msh"
    context = bpy.context
    scene = context.scene
    scene.unit_settings.scale_length = 0.01
    settings = scene.sofablend
    collection = context.collection
    initial_collection_count = len(bpy.data.collections)
    assert bpy.ops.sofablend.import_gmsh(filepath=str(fixture), units="MM") == {"FINISHED"}
    assert len(settings.bodies) == 1
    body = settings.bodies[settings.active_body]
    proxy = body.simulation_mesh
    assert body.kind == "SOFT" and body.collection is None
    assert tuple(proxy.users_collection) == (collection,)
    assert len(bpy.data.collections) == initial_collection_count
    assert len(proxy.data.vertices) == 9 and len(proxy.data.polygons) == 10
    positions = mesh_coordinates(proxy.data)
    assert np.allclose(positions.max(axis=0), (.7, .2, .2))
    tets, volume = tetrahedra(proxy["tets"], positions)
    assert len(tets) == 3 and np.isclose(volume, 0.004)
    regions = proxy["gmsh_physical_regions"]
    assert set(regions.keys()) == {"7", "8"}
    assert regions["7"]["name"] == "Outer Material" and list(regions["7"]["tets"]) == [0]
    assert regions["8"]["name"] == "Shared Region" and list(regions["8"]["tets"]) == [0, 1]

    render = bpy.data.objects.new("Render", proxy.data.copy())
    collection.objects.link(render)
    body.render_mesh = render
    origin = np.array([0.5, -0.25, 0.75], dtype=np.float32)
    render.location = origin.tolist()
    render.data.vertices.foreach_set("co", (positions - origin).ravel())
    render.data.update()
    render_rest = mesh_coordinates(render.data)
    assert bpy.ops.sofablend.import_gmsh(filepath=str(fixture), units="MM", destination="ACTIVE") == {"FINISHED"}
    imported = body.simulation_mesh
    assert len(settings.bodies) == 1 and body.render_mesh == render and imported != proxy
    assert imported.parent == render and imported.hide_get()
    assert proxy.name in bpy.data.objects
    assert np.allclose(mesh_coordinates(imported.data) + origin, positions)

    body.collision_enabled = False
    assert bpy.ops.sofablend.play() == {"FINISHED"}
    try:
        for _ in range(5):
            assert session.tick() is not None, session.status
        assert np.allclose(mesh_coordinates(render.data), mesh_coordinates(imported.data), atol=1e-6)
        assert mesh_coordinates(render.data)[:, 2].mean() < render_rest[:, 2].mean() - 0.1
    finally:
        assert bpy.ops.sofablend.stop() == {"FINISHED"}
    assert np.array_equal(mesh_coordinates(render.data), render_rest)

    with TemporaryDirectory() as directory:
        wrong = Path(directory) / "not_a_mesh.msh"
        wrong.write_text("not a Gmsh file", encoding="utf-8")
        assert_rejected(wrong, "MeshFormat header")
        surface = Path(directory) / "surface.msh"
        surface.write_text(
            "$MeshFormat\n2.2 0 8\n$EndMeshFormat\n$Nodes\n3\n1 0 0 0\n2 1 0 0\n3 0 1 0\n"
            "$EndNodes\n$Elements\n1\n1 2 2 0 1 1 2 3\n$EndElements\n",
            encoding="utf-8",
        )
        assert_rejected(surface, "no tetrahedral volume elements")
    print("Gmsh import verified: units, shared nodes, overlapping regions, untagged volume, mapping, and reset.")


if __name__ == "__main__":
    sofablend.register()
    try:
        test()
    finally:
        sofablend.unregister()
