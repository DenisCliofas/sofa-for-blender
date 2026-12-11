# SPDX-License-Identifier: GPL-3.0-or-later
"""Run with Blender in background mode from a source checkout."""
from pathlib import Path
from statistics import median
import sys
from time import perf_counter

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addons"))
import sofablend
from sofablend import session
from sofablend.tools import create_demo


def measure(solver, context):
    start = perf_counter()
    context.view_layer.update()
    solver.step()
    return ((perf_counter() - start) * 1000, solver.solve_ms, solver.transfer_ms, solver.write_ms)


def report(phase, samples):
    total, solve, transfer, write = map(median, zip(*samples))
    tail = np.percentile([sample[0] for sample in samples], 95)
    print(f"{phase}: update median {total:.2f} ms, p95 {tail:.2f} ms, "
          f"SOFA {solve:.2f} ms, transfer {transfer:.2f} ms, mesh write {write:.2f} ms", flush=True)


def benchmark(context):
    context.scene.unit_settings.scale_length = 0.001
    flap, sphere = create_demo(context.scene)
    session.play(context, use_timer=False)
    solver = session.active
    print(f"Flap: {len(flap['tets']) // 4} tetrahedra, {solver.interval * 1000:.2f} ms simulated per update")
    try:
        for _ in range(8):
            measure(solver, context)
        report("Free motion", [measure(solver, context) for _ in range(20)])
        for height in np.linspace(13, 5.5, 20)[1:]:
            sphere.location.z = height
            measure(solver, context)
        report("Sphere contact", [measure(solver, context) for _ in range(20)])
        assert solver.contact_iterations > 0
        sphere.location.z = 13
        for _ in range(20):
            measure(solver, context)
        solver.interaction.queue_cut(0, [
            [(-.004, -.013, .006), (-.004, -.013, -.004)],
            [(-.004, .013, .006), (-.004, .013, -.004)],
        ])
        report("Cut update", [measure(solver, context)])
        assert solver.removed_tets
        report("After cut", [measure(solver, context) for _ in range(20)])
    finally:
        session.stop()


if __name__ == "__main__":
    sofablend.register()
    try:
        benchmark(bpy.context)
    finally:
        sofablend.unregister()
