# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
import sys

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addons"))
import sofablend
from sofablend import session
from sofablend.scene_build import ARM_TAG, JAW_TAG, mesh_coordinates
from sofablend.tools import create_demo


def step(count):
    for _ in range(count):
        bpy.context.view_layer.update()
        session.active.step()


def test():
    context = bpy.context
    scene = context.scene
    scene.sofablend.solver_mode = "DIRECT"
    scene.sofablend.dt, scene.sofablend.substeps = 0.006, 2
    scene.unit_settings.scale_length = 0.001
    flap, sphere = create_demo(scene)
    bpy.data.objects.remove(sphere, do_unlink=True)
    rest = mesh_coordinates(flap.data)
    center = np.argmin(np.linalg.norm(rest - (0, 0, 4), axis=1))
    center_middle = np.argmin(np.linalg.norm(rest - (0, 0, 2), axis=1))
    scene.cursor.location = (25, 0, 2)
    assert bpy.ops.sofablend.grasper() == {"FINISHED"}
    grasper = context.view_layer.objects.active
    jaws = [child for child in grasper.children if JAW_TAG in child]
    arms = [child for child in grasper.children if ARM_TAG in child]
    assert len(jaws) == len(arms) == 2
    assert all(jaw.hide_viewport and len(jaw.data.vertices) == 8 for jaw in jaws)
    open_angles = [arm.rotation_euler.y for arm in arms]
    grasper.rotation_euler.y = -np.pi / 2
    context.view_layer.update()
    grasper_basis = grasper.matrix_basis.copy()
    jaw_bases = [jaw.matrix_basis.copy() for jaw in grasper.children]

    session.play(context, use_timer=False)
    try:
        interaction = session.active.interaction
        step(20)
        baseline = interaction.positions[0].copy()
        start = baseline[center]
        assert interaction.grab(0, start, 0.003)
        interaction.move_grab(start + (0, 0, 0.0025))
        step(14)
        lift = interaction.positions[0][center, 2] - baseline[center, 2]
        assert lift > 0.0015, lift
        interaction.release_grab(pin=True)
        step(10)
        assert interaction.positions[0][center, 2] > baseline[center, 2] + 0.0015
        interaction.pins.clear()
        step(24)
        assert abs(interaction.positions[0][center, 2] - baseline[center, 2]) < 0.00015

        interaction.probe = {
            "start": (start + (0, 0, 0.003)).tolist(),
            "center": (start + (0, 0, 0.0012)).tolist(),
            "radius": 0.0025,
        }
        step(12)
        assert interaction.positions[0][center, 2] < baseline[center, 2] - 0.0006
        interaction.probe = None
        step(24)
        assert abs(interaction.positions[0][center, 2] - baseline[center, 2]) < 0.00015

        grasper.location.x = 0
        step(3)
        grasper.sofablend_grasper_closed = True
        step(3)
        assert any(center_middle in grip.indices for grip in interaction.clamps[grasper])
        assert all(abs(arm.rotation_euler.y) < abs(angle) for arm, angle in zip(arms, open_angles, strict=True))
        mid_start = interaction.positions[0][center_middle, 2]
        for z in np.linspace(2, 5, 15)[1:]:
            grasper.location.z = z
            step(1)
        assert interaction.positions[0][center_middle, 2] > mid_start + 0.0012
        grasper.scale = (1.05, 1.1, 0.95)
        step(2)
        assert interaction.clamps[grasper]
        grasper.scale = (1, 1, 1)
        grasper.sofablend_grasper_closed = False
        grasper.location.x = 25
        step(24)
        assert not interaction.clamps
        assert abs(interaction.positions[0][center_middle, 2] - baseline[center_middle, 2]) < 0.00015

        # Closing angled jaws near the fixed edge previously destabilized SOFA contacts.
        grasper.location = (-8.9060934, 7.2211046, 3.1121646)
        grasper.rotation_euler.y = -0.72045857
        step(10)
        grasper.sofablend_grasper_closed = True
        step(40)
        assert interaction.clamps[grasper]
        grasper.sofablend_grasper_closed = False
        step(20)
        assert not interaction.clamps

        log = session.active.backend.log.read_text(encoding="utf-8", errors="replace")
        assert "[ERROR]" not in log, log
    finally:
        session.stop()
    assert np.array_equal(mesh_coordinates(flap.data), rest)
    assert grasper.matrix_basis == grasper_basis
    assert [jaw.matrix_basis for jaw in grasper.children] == jaw_bases
    assert [arm.rotation_euler.y for arm in arms] == open_angles
    assert not grasper.sofablend_grasper_closed
    print("Verified grab, temporary pin, poke, centre and fixed-edge grasp, release, and exact Stop reset.")


if __name__ == "__main__":
    sofablend.register()
    try:
        test()
    finally:
        sofablend.unregister()
