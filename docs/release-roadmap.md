# Roadmap to 1.0

Each milestone has an 8/10 gate. Core workflows, stability and diagnostics, usability, and verification are worth 2.5 points each.

| Milestone | Goal | Score |
| --- | --- | --- |
| 0.7 | Improve simulation stability, diagnostics, and dense-scene performance | **8.75/10** |
| 0.8 | Make runtime installation and the first simulation reproducible | In progress |
| 0.9 | Record tool motion and make timeline caches portable | Pending |
| 1.0 RC | Validate a clean install from the release ZIP and publish a prerelease | Pending |

## 0.7 evidence

- Core workflows 2.25/2.5. All 10 local Blender 5.3 tests passed. The 12,309-tet liver completed a refined cut and restored its source mesh on Stop.
- Stability and diagnostics 2.25/2.5. Non-finite output names the affected body and mesh. The Debug tab copies solver settings, active tools, and timings for failure reports.
- Usability 2/2.5. In the headless 12,288-tet flap test, contact updates fell from 1.49 s to 0.95 s and the 95th-percentile callback fell from 1.51 s to 1.19 ms. Dense free motion still took about 0.74 s per update.
- Verification 2.25/2.5. The source tests passed on Linux and Windows with Blender 4.5 LTS. The [flap benchmark](../tests/benchmark_simulation.py) reproduces the headless comparison. [GitHub Actions](https://github.com/DenisCliofas/sofa-for-blender/actions/runs/48880540597)
