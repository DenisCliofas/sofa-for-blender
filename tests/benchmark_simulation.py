# SPDX-License-Identifier: GPL-3.0-or-later
"""Run with Blender in background mode from a source checkout."""
from argparse import ArgumentParser
from pathlib import Path
from statistics import median
import sys
from time import perf_counter, sleep

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addons"))
import sofablend
from sofablend import session
from sofablend.tools import create_demo


def measure(solver, live):
    start = callback_start = perf_counter()
    tick = session.live_tick if live else session.tick
    steps = solver.steps
    longest = 0.0
    while solver.steps == steps:
        delay = tick()
        longest = max(longest, perf_counter() - callback_start)
        if delay is None:
            raise RuntimeError(session.status)
        if solver.steps == steps:
            sleep(delay)
            callback_start = perf_counter()
    return ((perf_counter() - start) * 1000, solver.solve_ms, solver.transfer_ms, solver.write_ms, longest * 1000)


def report(phase, samples):
    total, solve, transfer, write, _ = map(median, zip(*samples))
    tail = np.percentile([sample[0] for sample in samples], 95)
    callback_tail = np.percentile([sample[4] for sample in samples], 95)
    print(f"{phase}: update median {total:.2f} ms, p95 {tail:.2f} ms, "
          f"SOFA {solve:.2f} ms, transfer/wait {transfer:.2f} ms, mesh write {write:.2f} ms, "
          f"longest callback p95 {callback_tail:.2f} ms", flush=True)


def benchmark(context, options):
    context.scene.unit_settings.scale_length = 0.001
    settings = context.scene.sofablend
    settings.solver_mode = "DIRECT"
    settings.dt, settings.substeps = 0.006, 2
    dimensions = (17, 17, 9) if options.dense else (9, 9, 3)
    flap, sphere = create_demo(context.scene, dimensions)
    session.play(context, use_timer=False)
    solver = session.active
    mode = "live callbacks" if options.live else "blocking callbacks"
    print(f"Flap: {len(flap['tets']) // 4} tetrahedra, {solver.interval * 1000:.2f} ms simulated per update, {mode}")
    try:
        for _ in range(8):
            measure(solver, options.live)
        report("Free motion", [measure(solver, options.live) for _ in range(20)])
        for height in np.linspace(13, 5.5, 20)[1:]:
            sphere.location.z = height
            measure(solver, options.live)
        report("Sphere contact", [measure(solver, options.live) for _ in range(20)])
        assert solver.contact_iterations > 0
        sphere.location.z = 13
        for _ in range(20):
            measure(solver, options.live)
        solver.interaction.queue_cut(0, [
            [(-.004, -.013, .006), (-.004, -.013, -.004)],
            [(-.004, .013, .006), (-.004, .013, -.004)],
        ])
        report("Cut update", [measure(solver, options.live)])
        assert solver.removed_tets
        report("After cut", [measure(solver, options.live) for _ in range(20)])
    finally:
        session.stop()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--dense", action="store_true", help="Use a 12,288-tetrahedron flap")
    parser.add_argument("--live", action="store_true", help="Measure the non-blocking viewport timer")
    options = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    sofablend.register()
    try:
        benchmark(bpy.context, options)
    finally:
        sofablend.unregister()
