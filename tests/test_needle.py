# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
import sys

import bpy
from mathutils import Vector
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addons"))
import sofablend
from sofablend import session
from sofablend.needle import crossings
from sofablend.scene_build import NEEDLE_TAG, mesh_coordinates
from sofablend.stitch import SurfacePoint, make_plan, start_stitch
from sofablend.tools import create_demo


def move(obj, axis, goal, count):
    for value in np.linspace(obj.location[axis], goal, count + 1)[1:]:
        obj.location[axis] = value
        assert session.tick() is not None, session.status


def test_stitch(needle, flap, shape):
    context = bpy.context
    needle.sofablend_needle_shape = shape
    needle.sofablend_stitch_speed_mm = 40
    rest = mesh_coordinates(flap.data)
    basis = needle.matrix_basis.copy()
    session.play(context, use_timer=False)
    try:
        current = session.active
        for _ in range(20):
            assert session.tick() is not None, session.status

        def pick(coords, normal):
            index = np.flatnonzero(np.all(np.isclose(rest, coords), axis=1))[0]
            return SurfacePoint(0, Vector(current.interaction.positions[0][index] / current.scale), Vector(normal))

        if shape == "CURVED":
            entry = pick((-5, 0, 4), (0, 0, 1))
            exit = pick((5, 0, 4), (0, 0, 1))
            far = SurfacePoint(0, exit.point + Vector((40, 0, 0)), exit.normal)
            try:
                make_plan(current.needles, needle, entry, far)
            except ValueError as error:
                assert "twice the Curve Radius" in str(error)
            else:
                raise AssertionError("Stitch accepted an exit outside the needle's diameter")
        else:
            entry = pick((0, 0, 4), (0, 0, 1))
            exit = pick((0, 0, 0), (0, 0, -1))
        plan = make_plan(current.needles, needle, entry, exit)
        assert (plan.path.sample(plan.path.distance)[0] - exit.point).length < 1e-5
        if shape == "CURVED":
            assert plan.path.sample(plan.path.distance / 2)[0].z < min(entry.point.z, exit.point.z) - 1
        start_stitch(current.needles, needle, plan)
        initial_travel = plan.travel
        events = set()
        for _ in range(100):
            assert session.tick() is not None, session.status
            events.update(point.entering for point in current.needles.punctures[needle])
            if plan.finished:
                break
        assert plan.finished and events == {True, False}, (shape, plan.travel, events)
        assert initial_travel < 0 and not current.needles.stitches
        assert not current.needles.punctures[needle], shape
    finally:
        session.stop()
    assert needle.matrix_basis == basis and np.array_equal(rest, mesh_coordinates(flap.data))


def test():
    triangle = np.array([(0, 0, 0), (1, 0, 0), (0, 1, 0)], dtype=float)
    face = np.array([[0, 1, 2]])
    above, below = np.array([(0.2, 0.2, 1), (0.2, 0.2, -1)])
    assert len(list(crossings(above, below, triangle, face, np.array((0, 0, -1)), 0.5))) == 1
    assert not list(crossings(above, below, triangle, face, np.array((1, 0, 0)), 0.5))
    context = bpy.context
    scene = context.scene
    scene.sofablend.solver_mode = "DIRECT"
    scene.sofablend.dt, scene.sofablend.substeps = 0.006, 2
    scene.unit_settings.scale_length = 0.001
    flap, sphere = create_demo(scene)
    bpy.data.objects.remove(sphere, do_unlink=True)
    scene.sofablend.bodies[0].puncturable = True
    scene.cursor.location = (0.55, 0.45, 8)
    assert bpy.ops.sofablend.needle() == {"FINISHED"}
    needle = context.object
    assert NEEDLE_TAG in needle
    assert np.isclose(np.ptp(mesh_coordinates(needle.data)[:, 2]), 14)
    context.view_layer.update()
    start = needle.matrix_basis.copy()
    rest = mesh_coordinates(flap.data)

    session.play(context, use_timer=False)
    try:
        current = session.active
        for _ in range(20):
            assert session.tick() is not None, session.status
        move(needle, 2, 2, 12)
        points = current.needles.punctures[needle]
        assert len(points) == 1 and points[0].entering, points
        move(needle, 2, -2, 8)
        points = current.needles.punctures[needle]
        assert [point.entering for point in points] == [True, False], points
        entry = points[0]
        before = entry.position(current.interaction.positions)
        move(needle, 0, 2, 20)
        after = entry.position(current.interaction.positions)
        assert after[0] - before[0] > 0.0002, (before, after)
        move(needle, 2, 8, 20)
        assert not current.needles.punctures[needle]
        assert np.isfinite(mesh_coordinates(flap.data)).all()
        log = current.backend.log.read_text(encoding="utf-8", errors="replace")
        assert "[ERROR]" not in log, log
    finally:
        session.stop()
    assert np.array_equal(mesh_coordinates(flap.data), rest) and needle.matrix_basis == start
    print("Straight needle detected entry and exit, moved the embedded points, released, and reset.")
    test_stitch(needle, flap, "STRAIGHT")
    test_stitch(needle, flap, "CURVED")
    print("Straight and curved automatic stitches followed both points, cleared the needle, and reset.")


if __name__ == "__main__":
    sofablend.register()
    try:
        test()
    finally:
        sofablend.unregister()
