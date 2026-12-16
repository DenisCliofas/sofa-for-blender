# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
import sys

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addons"))
import sofablend
from sofablend import session
from sofablend.scene_build import CAPSULE_TAG, PLANE_TAG, mesh_coordinates, plane_pose
from sofablend.tools import create_demo


def step(count=1):
    for _ in range(count):
        assert session.tick() is not None, session.status


def test():
    context = bpy.context
    scene = context.scene
    scene.sofablend.solver_mode = "DIRECT"
    scene.sofablend.dt, scene.sofablend.substeps = 0.006, 2
    scene.unit_settings.scale_length = 0.001
    flap, sphere = create_demo(scene)
    bpy.data.objects.remove(sphere, do_unlink=True)
    rest = mesh_coordinates(flap.data)
    top = np.flatnonzero(np.all(np.isclose(rest, (0, 0, 4)), axis=1))[0]
    bottom = np.flatnonzero(np.all(np.isclose(rest, (0, 0, 0)), axis=1))[0]

    scene.cursor.location = (0, 0.45, 13)
    assert bpy.ops.sofablend.add_collider(kind="CAPSULE") == {"FINISHED"}
    capsule = context.object
    assert CAPSULE_TAG in capsule
    capsule.sofablend_capsule_radius_mm = 3.5
    capsule.sofablend_capsule_length_mm = 10
    assert np.allclose(np.ptp(mesh_coordinates(capsule.data), axis=0), (7, 7, 17))
    capsule.rotation_euler.y = np.pi / 2
    scene.cursor.location = (1000, 0, -10)
    assert bpy.ops.sofablend.add_collider(kind="PLANE") == {"FINISHED"}
    plane = context.object
    assert PLANE_TAG in plane
    plane.rotation_euler.y = np.pi / 2
    context.view_layer.update()
    assert np.allclose(plane_pose(plane, 0.001)[1], (1, 0, 0), atol=1e-6)
    plane.rotation_euler.y = 0
    context.view_layer.update()
    capsule_basis = capsule.matrix_basis.copy()
    plane_basis = plane.matrix_basis.copy()

    session.play(context, use_timer=False)
    try:
        step(20)
        sag = mesh_coordinates(flap.data)
        for height in np.linspace(13, 5.8, 61)[1:]:
            capsule.location.z = height
            step()
        pushed = mesh_coordinates(flap.data)
        assert pushed[top, 2] < sag[top, 2] - 0.6, (sag[top, 2], pushed[top, 2])
        assert session.active.contact_iterations > 0

        capsule.location.z = 13
        step(25)
        for height in np.linspace(-10, 0.6, 25)[1:]:
            plane.location.z = height
            step()
        step(15)
        lifted = mesh_coordinates(flap.data)
        assert lifted[bottom, 2] > sag[bottom, 2] + 0.5
        assert lifted[bottom, 2] > 0.45, lifted[bottom, 2]
        assert np.isfinite(lifted).all()
        log = session.active.backend.log.read_text(encoding="utf-8", errors="replace")
        assert "[ERROR]" not in log, log
        print(f"Capsule pressed {sag[top, 2] - pushed[top, 2]:.2f} mm; infinite plane "
              f"raised tissue to Z {lifted[bottom, 2]:.2f} mm outside its drawn outline.")
    finally:
        session.stop()
    assert np.array_equal(mesh_coordinates(flap.data), rest)
    assert capsule.matrix_basis == capsule_basis
    assert plane.matrix_basis == plane_basis


if __name__ == "__main__":
    sofablend.register()
    try:
        test()
    finally:
        sofablend.unregister()
