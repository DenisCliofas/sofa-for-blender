# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
import sys
from time import monotonic, sleep

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addons"))
import sofablend
from sofablend import session
from sofablend.scene_build import mesh_coordinates
from sofablend.tools import create_demo


def step(count=1):
    for _ in range(count):
        assert session.tick() is not None, session.status


def cut(current, x):
    current.interaction.queue_cut(
        0, [[(x, -.013, .0045), (x, -.013, -.0015)], [(x, .013, .0045), (x, .013, -.0015)]],
        refined=True,
    )
    step()
    assert current.refining_cut
    start = monotonic()
    while current.refining_cut:
        sleep(0.01)
        step()
    print(f"Live cut at {x * 1000:.1f} mm finished in {(monotonic() - start) * 1000:.0f} ms")


def test():
    context = bpy.context
    scene = context.scene
    scene.unit_settings.scale_length = 0.001
    flap, sphere = create_demo(scene)
    bpy.data.objects.remove(sphere, do_unlink=True)
    mesh = flap.data
    mesh.shade_smooth()
    rest = mesh_coordinates(mesh)
    original_tets = list(flap["tets"])
    fixed = np.isclose(np.abs(rest[:, 0]), 10)
    session.play(context, use_timer=False)
    try:
        current = session.active
        step(20)
        before = current.interaction.positions[0].copy()
        cut(current, .0006)
        assert current.refined_tets > len(original_tets) // 4, current.cut_notice
        assert flap.data != mesh
        assert all(face.use_smooth for face in flap.data.polygons)
        assert flap.data.materials[1].name == "SOFA Cut Interior"
        assert {face.material_index for face in flap.data.polygons} == {0, 1}
        assert any(edge.use_edge_sharp for edge in flap.data.edges)
        assert flap.data.uv_layers.get("UVMap") is not None
        assert list(flap["tets"]) == original_tets
        after = current.interaction.positions[0].copy()
        assert len(after) > len(rest) and np.isfinite(after).all()
        assert np.array_equal(after[:len(rest)][fixed], before[fixed])
        step(8)
        assert not np.array_equal(after, current.interaction.positions[0])

        last_count = current.refined_tets
        cut(current, -.0047)
        assert current.refined_tets > last_count, current.cut_notice
        assert all(face.use_smooth for face in flap.data.polygons)
        step(18)
        assert np.isfinite(current.interaction.positions[0]).all()
    finally:
        session.stop()
    assert flap.data == mesh and np.array_equal(rest, mesh_coordinates(mesh))

    scene.sofablend.bodies[0].self_collision = True
    session.play(context, use_timer=False)
    try:
        current = session.active
        cut(current, .0006)
        assert "Self Collision" in current.cut_notice
        assert current.refined_tets == 0 and flap.data == mesh
        step()
    finally:
        session.stop()
    print("Verified successive refined cuts, fixed vertices, resumed motion, self-collision guard, and Stop.")


if __name__ == "__main__":
    sofablend.register()
    try:
        test()
    finally:
        sofablend.unregister()
