# SPDX-License-Identifier: GPL-3.0-or-later
"""Run with Blender --background --factory-startup --python-exit-code 1."""
from pathlib import Path
import sys
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import patch

import bpy
from mathutils import Matrix
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addons"))
import sofablend
from sofablend import props, session, ui
from sofablend.frames import object_to_sofa, sofa_to_object
from sofablend.scene_build import build_scene


def positions(obj):
    coordinates = np.empty(len(obj.data.vertices) * 3, dtype=np.float32)
    obj.data.vertices.foreach_get("co", coordinates)
    return coordinates.reshape(-1, 3)


class RecordingLayout:
    def __init__(self):
        self.calls = []
        self.enabled = True

    def panel(self, name, **kwargs):
        self.calls.append(("panel", (name,)))
        return self, self

    def __getattr__(self, name):
        def record(*args, **kwargs):
            self.calls.append((name, args))
            return self
        return record


def check_tabs(context):
    physics_fields = {
        "dt", "substeps", "gravity", "alarm_distance_mm", "contact_distance_mm", "friction",
        "contact_iterations", "contact_tolerance_exponent",
    }
    for tab in ("SIM", "PHYSICS", "TOOLS", "DEBUG"):
        context.scene.sofablend.tab = tab
        panel = type("Panel", (), {"layout": RecordingLayout()})()
        ui.SOFABLEND_PT_main.draw(panel, context)
        operators = [args[0] for method, args in panel.layout.calls if method == "operator"]
        assert operators[:3] == ["sofablend.play", "sofablend.pause", "sofablend.stop"]
        assert "sofablend.check_runtime" not in operators
        fields = {args[1] for method, args in panel.layout.calls if method == "prop"}
        assert fields.intersection(physics_fields) == (physics_fields if tab == "PHYSICS" else set())
        settings = context.scene.sofablend
        active_soft = settings.active_body < len(settings.bodies) and settings.bodies[settings.active_body].kind == "SOFT"
        assert operators.count("sofablend.tetrahedralize") == int(tab == "SIM" and active_soft)


def test():
    context = bpy.context
    scene = context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 0.001
    preferences = SimpleNamespace(
        layout=RecordingLayout(), runtime_mode="AUTO", detected_python="python", detected_root="SOFA",
    )
    props.SofaPreferences.draw(preferences, context)
    assert ("operator", ("sofablend.check_runtime",)) in preferences.layout.calls
    check_tabs(context)
    assert bpy.ops.sofablend.demo() == {"FINISHED"}
    sphere = context.view_layer.objects.active
    assert sphere.display_type == "SOLID"
    flap = scene.sofablend.bodies[0].collection.objects[0]
    context.view_layer.update()
    assert np.isclose(sphere.sofablend_sphere_radius_mm, 4)
    sphere.sofablend_sphere_radius_mm = 6
    sphere.sofablend_sphere_contact_offset_mm = 0.25
    context.view_layer.update()
    spec, *_ = build_scene(scene)
    assert np.isclose(sphere.sofablend_sphere_radius_mm, 6)
    assert np.isclose(spec["spheres"][0]["radius"], 0.006)
    assert np.isclose(spec["spheres"][0]["contact_offset"], 0.00025)
    assert np.isclose(sphere.dimensions.z, 12)
    assert bpy.ops.object.transform_apply(location=False, rotation=False, scale=True) == {"FINISHED"}
    context.view_layer.update()
    assert np.isclose(sphere.sofablend_sphere_radius_mm, 6)
    sphere.sofablend_sphere_radius_mm = 4
    sphere.sofablend_sphere_contact_offset_mm = 0
    context.view_layer.update()
    rest = positions(flap)
    sphere_basis = sphere.matrix_basis.copy()
    matrix = Matrix.Translation((3, 4, -1)) @ Matrix.Rotation(0.5, 4, "X") @ Matrix.Scale(2, 4)
    assert np.allclose(sofa_to_object(object_to_sofa(rest, matrix, 0.001), matrix, 0.001), rest)
    check_tabs(context)

    assert bpy.ops.sofablend.play() == {"FINISHED"}
    assert bpy.app.timers.is_registered(session.live_tick)
    assert bpy.ops.sofablend.pause() == {"FINISHED"}
    assert session.tick() > 0 and session.active.steps == 0
    assert np.array_equal(positions(flap), rest)
    assert bpy.ops.sofablend.play() == {"FINISHED"}
    updates_per_phase = max(1, round(0.24 / session.active.interval))
    for _ in range(updates_per_phase):
        assert session.tick() is not None, session.status
    sag = positions(flap)
    fixed = np.isclose(np.abs(rest[:, 0]), 10)
    center_top = np.flatnonzero(np.all(np.isclose(rest, [0, 0, 4]), axis=1))[0]
    assert np.allclose(sag[fixed], rest[fixed], atol=1e-5)
    assert sag[center_top, 2] < rest[center_top, 2] - 0.01
    assert session.active.contact_iterations == 0
    mirrored = np.lexsort((rest[:, 2], rest[:, 1], -rest[:, 0]))
    original = np.lexsort((rest[:, 2], rest[:, 1], rest[:, 0]))
    assert np.max(np.abs(sag[mirrored, 2] - sag[original, 2])) < 0.15

    for height in np.linspace(13, 5.5, updates_per_phase + 1)[1:]:
        sphere.location.z = height
        assert session.tick() is not None, session.status
    pushed = positions(flap)
    assert np.isfinite(pushed).all()
    assert pushed[center_top, 2] < sag[center_top, 2] - 0.7
    assert np.linalg.norm(pushed[center_top] - np.asarray(sphere.location)) >= 3.9
    assert np.allclose(pushed[fixed], rest[fixed], atol=1e-5)
    assert 0 < session.active.contact_iterations <= scene.sofablend.contact_iterations
    assert session.active.solve_ms > 0
    assert session.active.transfer_ms >= 0

    for height in np.linspace(5.5, 12, updates_per_phase + 1)[1:]:
        sphere.location.z = height
        assert session.tick() is not None, session.status
    for _ in range(updates_per_phase):
        assert session.tick() is not None, session.status
    recovered = positions(flap)
    assert session.active.contact_iterations == 0
    assert np.isclose(recovered[center_top, 2], sag[center_top, 2], atol=0.1)
    assert np.allclose(recovered[fixed], rest[fixed], atol=1e-5)
    log = session.active.backend.log.read_text(encoding="utf-8", errors="replace")
    assert "[ERROR]" not in log, log
    assert "[SceneCheckMissingRequiredPlugin]" not in log, log
    print(f"Flap center Z in mm: rest {rest[center_top, 2]:.3f}, "
          f"gravity {sag[center_top, 2]:.3f}, pushed {pushed[center_top, 2]:.3f}, "
          f"released {recovered[center_top, 2]:.3f}")
    check_tabs(context)
    assert bpy.ops.sofablend.stop() == {"FINISHED"}
    assert not bpy.app.timers.is_registered(session.live_tick)
    assert np.array_equal(positions(flap), rest)
    assert sphere.matrix_basis == sphere_basis

    session.play(context, use_timer=False)
    current = session.active
    assert session.live_tick() is not None
    assert current.pending_step is not None and current.steps == 0
    assert np.array_equal(positions(flap), rest)
    assert bpy.ops.sofablend.pause() == {"FINISHED"}
    deadline = monotonic() + 5
    while current.pending_step is not None:
        assert monotonic() < deadline and session.live_tick() is not None, session.status
        sleep(0.004)
    assert current.steps == current.count
    assert session.live_tick() == 0.15 and current.steps == current.count
    assert bpy.ops.sofablend.play() == {"FINISHED"}
    assert session.live_tick() is not None and current.pending_step is not None
    assert bpy.ops.sofablend.stop() == {"FINISHED"}
    assert session.active is None and current.backend.process is None
    assert np.array_equal(positions(flap), rest)

    session.play(context, use_timer=False)
    assert session.tick() is not None
    current = session.active
    assert current.update_ms > 0 and current.prepare_ms >= 0 and current.record_ms == 0
    completed = current.steps
    current.interaction.queue_cut(0, [
        [(-.004, -.013, .006), (-.004, -.013, -.004)],
        [(-.004, .013, .006), (-.004, .013, -.004)],
    ])
    error = RuntimeError("SOFA returned non-finite vertex positions on 'SOFA Flap'")
    with patch.object(current.backend, "finish_step", side_effect=error):
        assert session.tick() is None
    assert session.active is None and np.array_equal(positions(flap), rest)
    assert "SOFA Flap" in session.last_failure
    assert f"Completed: {completed} steps" in session.last_failure
    assert "During: cut stroke" in session.last_failure
    assert bpy.ops.sofablend.copy_failure.poll()
    scene.sofablend.bodies[0].kind = "RIGID"
    check_tabs(context)


if __name__ == "__main__":
    sofablend.register()
    try:
        test()
    finally:
        sofablend.unregister()
