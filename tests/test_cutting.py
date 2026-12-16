# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
import sys
from types import MethodType, SimpleNamespace
from unittest.mock import patch

import bpy
from mathutils import Vector
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addons"))
import sofablend
from sofablend import session, tissue_tool
from sofablend.scene_build import mesh_coordinates
from sofablend.tools import create_demo
from sofablend.topology import cell_bounds, sphere_hits, triangle_hits


def step(count=1):
    for _ in range(count):
        bpy.context.view_layer.update()
        session.active.step()


def test_intersections():
    cells = np.array([[[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]]], dtype=float)
    bounds = cell_bounds(cells)
    assert triangle_hits(cells, bounds, np.array([[-0.1, -0.1, 0.3], [1, 0, 0.3], [0, 1, 0.3]])).tolist() == [0]
    assert not len(triangle_hits(cells, bounds, np.array([[0.8, 0.8, 0], [0.8, 0, 0.8], [0, 0.8, 0.8]])))
    assert sphere_hits(cells, bounds, np.array([0.2, 0.2, 0.2]), 0.01).tolist() == [0]
    assert sphere_hits(cells, bounds, np.array([0.4, 0.4, 0.4]), 0.12).tolist() == [0]
    assert not len(sphere_hits(cells, bounds, np.array([0.7, 0.7, 0.7]), 0.3))


def draw_viewport_cut(current):
    # An orthographic viewport with the tissue entering the stroke at y=20 pixels.
    ray = Vector((0, 0, -1))

    def project(_region, _view, pixel, depth):
        return Vector((-4, (pixel[1] - 50) * 0.2, depth.z))

    def pick(_context, pixel):
        body = 0 if 20 <= pixel[1] <= 80 else None
        return body, project(None, None, pixel, Vector((0, 0, 4))), ray, -ray

    tool = SimpleNamespace(
        simulation=current, owns_left_click=False, drag_depth=None, cut_body=None, stroke=[], stroke_pixels=[],
        settings=SimpleNamespace(tissue_mode="CUT", tissue_radius_mm=6, tissue_cut_method="REMOVE"),
        view=SimpleNamespace(view_location=Vector((0, 0, 0))),
        region=SimpleNamespace(x=0, y=0, width=100, height=100),
        area=SimpleNamespace(tag_redraw=lambda: None), pick=pick,
        set_preview=lambda *_args: None,
    )
    operator = tissue_tool.SOFABLEND_OT_tissue_tool
    for name in ("advance_cut", "sample_cut", "cut_plane_point", "extend_cut"):
        setattr(tool, name, MethodType(getattr(operator, name), tool))

    def event(kind, value, y):
        return operator.modal(tool, None, SimpleNamespace(type=kind, value=value, mouse_x=50, mouse_y=y))

    with (patch.object(tissue_tool, "running_tool", tool),
          patch.object(tissue_tool, "over_viewport_controls", return_value=False),
          patch.object(tissue_tool.view3d_utils, "region_2d_to_location_3d", project),
          patch.object(tissue_tool.view3d_utils, "region_2d_to_vector_3d", return_value=ray)):
        assert event("LEFTMOUSE", "PRESS", 0) == {"RUNNING_MODAL"}
        assert event("LEFTMOUSE", "RELEASE", 10) == {"RUNNING_MODAL"}
        assert not current.interaction.cuts and not tool.stroke_pixels
        assert event("LEFTMOUSE", "PRESS", 0) == {"RUNNING_MODAL"}
        assert event("MOUSEMOVE", "NOTHING", 95) == {"RUNNING_MODAL"}
        assert tool.cut_body == 0
        assert event("LEFTMOUSE", "RELEASE", 99) == {"RUNNING_MODAL"}
        assert len(current.interaction.cuts) == 1 and not tool.stroke_pixels


def test():
    test_intersections()
    context = bpy.context
    scene = context.scene
    scene.unit_settings.scale_length = 0.001
    flap, collider = create_demo(scene)
    bpy.data.objects.remove(collider, do_unlink=True)
    original = flap.data
    rest = mesh_coordinates(original)
    render = bpy.data.objects.new("Mapped Tissue", original.copy())
    scene.sofablend.bodies[0].collection.objects.link(render)
    scene.sofablend.bodies[0].render_mesh = render
    render_source = render.data
    render_source.uv_layers.new(name="Original UV")
    protected, collider = create_demo(scene)
    bpy.data.objects.remove(collider, do_unlink=True)
    protected.location.x = 30
    scene.sofablend.bodies[1].cuttable = False
    protected_source = protected.data

    scene.cursor.location = (5, 0, 8)
    assert bpy.ops.sofablend.add_cutter(kind="BLADE") == {"FINISHED"}
    blade = context.object
    blade.rotation_euler.z = np.pi / 2
    scene.cursor.location = (50, 0, 1)
    assert bpy.ops.sofablend.add_cutter(kind="MELTER") == {"FINISHED"}
    melter = context.object
    context.view_layer.update()
    blade_rest = blade.matrix_basis.copy()
    melter_rest = melter.matrix_basis.copy()

    session.play(context, use_timer=False)
    try:
        current = session.active
        step(6)
        interaction = current.interaction
        before = interaction.positions[0].copy()
        draw_viewport_cut(current)
        step()
        assert 0 < current.removed_tets < len(flap["tets"]) // 4
        assert flap.data != original and render.data != render_source
        assert flap.data.polygons and render.data.polygons
        fixed = np.where(rest[:, 0] == -10)[0]
        assert np.array_equal(interaction.positions[0][fixed], before[fixed])
        assert np.isfinite(mesh_coordinates(render.data)).all()
        after_stroke = current.removed_tets
        step()
        assert current.removed_tets == after_stroke

        # Sample the armed blade above the flap, then sweep its edge through it.
        blade.sofablend_cutter_enabled = True
        step()
        blade.location.z = -1
        step()
        assert current.removed_tets > after_stroke
        blade.sofablend_cutter_enabled = False
        after_blade = current.removed_tets

        melter.location = (7.5, 6.5, 2)
        step()
        assert current.removed_tets == after_blade
        melter.sofablend_cutter_enabled = True
        step()
        assert current.removed_tets > after_blade
        melter.location = (15, 0, 0)
        melter.scale = (15, 15, 15)
        step(2)
        assert current.removed_tets == len(flap["tets"]) // 4
        assert not render.data.polygons and not flap.data.polygons
        assert not len(interaction.surface[0]) and protected.data == protected_source
        log = current.backend.log.read_text(encoding="utf-8", errors="replace")
        assert "[ERROR]" not in log, log
    finally:
        session.stop()

    assert flap.data == original and render.data == render_source
    assert render.data.uv_layers.get("Original UV") is not None
    assert np.array_equal(rest, mesh_coordinates(flap.data))
    assert blade.matrix_basis == blade_rest and melter.matrix_basis == melter_rest
    assert not blade.sofablend_cutter_enabled and not melter.sofablend_cutter_enabled
    assert not any(mesh.name.endswith("Cut Preview") for mesh in bpy.data.meshes)
    print("Verified stroke, blade sweep, melting, protected bodies, full removal, and exact Stop reset.")


if __name__ == "__main__":
    sofablend.register()
    try:
        test()
    finally:
        sofablend.unregister()
