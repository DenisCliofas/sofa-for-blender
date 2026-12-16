# Roadmap to 1.0

Each milestone has an 8/10 gate. Core workflows, stability and diagnostics, usability, and verification are worth 2.5 points each.

| Milestone | Goal | Score |
| --- | --- | --- |
| 0.7 | Improve simulation stability, diagnostics, and dense-scene performance | **8.75/10** |
| 0.8 | Make runtime installation and the first simulation reproducible | **8.75/10** |
| 0.9 | Record tool motion and make timeline caches portable | **8.5/10** |
| 1.0 RC | Validate a clean install from the release ZIP and publish a prerelease | **8.75/10** |

## 0.7 evidence

- Core workflows 2.25/2.5. All 10 local Blender 5.3 tests passed. The 12,309-tet liver completed a refined cut and restored its source mesh on Stop.
- Stability and diagnostics 2.25/2.5. Non-finite output names the affected body and mesh. The Debug tab copies solver settings, active tools, and timings for failure reports.
- Usability 2/2.5. In the headless 12,288-tet flap test, contact updates fell from 1.49 s to 0.95 s and the 95th-percentile callback fell from 1.51 s to 1.19 ms. Dense free motion still took about 0.74 s per update.
- Verification 2.25/2.5. The source tests passed on Linux and Windows with Blender 4.5 LTS. The [flap benchmark](../tests/benchmark_simulation.py) reproduces the headless comparison. [GitHub Actions](https://github.com/DenisCliofas/sofa-for-blender/actions/runs/48880540597)

## 0.8 evidence

- Core workflows 2.25/2.5. The setup script installs a supported runtime and Blender finds it in Automatic mode. Custom mode supports a separately installed runtime.
- Stability and diagnostics 2.25/2.5. Setup verifies the archive before extraction and checks the Python environment before activating it. A bad archive was rejected and a working installation was reused on rerun.
- Usability 2/2.5. The setup script removes manual path entry for managed installs. A separate Python 3.12 installation is required.
- Verification 2.25/2.5. A clean profile installed the real extension ZIP, checked the runtime, and simulated the demo on Windows and Linux. The complete online setup also passed locally on Windows. [GitHub Actions](https://github.com/DenisCliofas/sofa-for-blender/actions/runs/48881674992)

## 0.9 evidence

- Core workflows 2.25/2.5. Record moving tools as native Actions and collect both fixed-topology MDD bakes and topology-changing USD recordings.
- Stability and diagnostics 2.25/2.5. Tool poses are captured before each worker request. Existing authored Actions are preserved. The cache collector verifies the source files before repointing the project.
- Usability 2/2.5. Tool recording is optional. Save the `.blend` after collecting and transfer it together with `sofablend-cache`.
- Verification 2/2.5. The local tests replayed both cache formats after moving the project. They also checked that tool poses survive save and reopen, and that a cancelled retake preserves the previous cache.

## 1.0 RC evidence

- Core workflows 2.25/2.5. The packaged add-on covers simulation, meshing, tissue interaction, timeline baking, live recording, and cache collection.
- Stability and diagnostics 2.25/2.5. The release checks cover worker cancellation, exact restoration on Stop, and portable playback. Dense free motion is still the main performance limitation.
- Usability 2/2.5. The release includes a verified runtime setup script and a short quick start. Python and optional meshing or refinement dependencies are installed separately.
- Verification 2.25/2.5. Blender installed and ran the exact release ZIP in a clean Windows profile. All 10 local Blender 5.3 tests passed, and the packaged smoke test and regression suite ran on Windows and Linux with Blender 4.5 LTS. macOS remains unverified. [Release validation](https://github.com/DenisCliofas/sofa-for-blender/actions/runs/48941422989)

## 1.0 RC 2 follow-up

- The same release ZIP passed clean installation and reopened a recorded RC 1 project on Windows and Linux with Blender 4.5 LTS. The upgraded project retained its existing physics settings and portable cut cache. [RC 2 validation](https://github.com/DenisCliofas/sofa-for-blender/actions/runs/49734851220)
- All ten local Blender 5.3 regressions passed on Windows. The installable ZIP also passed the optional MeshRefinement test. The anatomical liver refined cut retained smooth shading, cut materials, and rest-space texture coordinates after reopening the recording.
- On the 12,309-tet liver, contact-phase updates took about 55–92 ms in two scripted runs. Temporary sphere overlap reached 2.5–3.3 mm. Both runs recovered to zero inverted tetrahedra after withdrawal. Dense contact speed and deep penetration remain open. [Published prerelease](https://github.com/DenisCliofas/sofa-for-blender/releases/tag/v1.0.0-rc.2)
