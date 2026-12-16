# SOFA for Blender

Run interactive SOFA soft-body simulations inside Blender.

[Download 1.0 RC 2](https://github.com/DenisCliofas/sofa-for-blender/releases/tag/v1.0.0-rc.2) · [Watch the liver showcase](https://github.com/DenisCliofas/sofa-for-blender/releases/download/v0.6.0-rc.1/sofa-for-blender-liver.mp4) · [User guide](docs/user-guide.md)

[![Animated liver demo showing probe contact and a refined cut. Open the full video.](docs/media/liver-preview.gif)](https://github.com/DenisCliofas/sofa-for-blender/releases/download/v0.6.0-rc.1/sofa-for-blender-liver.mp4)

## Requirements

- [Blender 4.5 or later](https://www.blender.org/download/)
- [64-bit Python 3.12](https://www.python.org/downloads/release/python-31210/)
- Windows x64 requires the [Microsoft Visual C++ Redistributable (x64)](https://aka.ms/vs/17/release/vc_redist.x64.exe). Linux x64 requires `unzip` and the [SOFA system dependencies](https://github.com/sofa-framework/sofa/releases/tag/v26.06.00#required-dependencies-).

## Install on Windows

1. Download `setup_runtime.py` and `sofablend-1.0.0-rc.2.zip` from the [release page](https://github.com/DenisCliofas/sofa-for-blender/releases/tag/v1.0.0-rc.2).
2. In PowerShell, run `py -3.12 .\setup_runtime.py` from the download folder. It installs and verifies SOFA 26.06 and its Python dependencies.
3. In Blender, choose **Edit → Preferences → Get Extensions → Install from Disk** and select the add-on ZIP. Under **Add-ons → SOFA for Blender**, leave **SOFA Runtime** on **Automatic** and click **Check SOFA Runtime**.
4. In the 3D Viewport, press **N** and choose **SOFA → Sim → Create Demo Flap → Play**. Press **G**, then **Z**, and move the selected sphere down to press the flap.

On Linux, run `python3.12 setup_runtime.py` for step 2. The [runtime setup guide](docs/install-runtime.md) covers offline archives and manually configured runtimes.

## Features

- Simulate tetrahedral soft bodies with rigid colliders, pins, and attachments.
- Generate tet meshes with fTetWild or import them from Gmsh.
- Grab, poke, cut, melt, or puncture tissue in the viewport.
- Bake deformation, record cuts and tool motion, and move timeline caches with the project.

## Use cases

- **Medical visualization and animation.** Show an organ deforming under a probe or tissue opening along a cut. Record the simulation, review it on Blender’s timeline, and render it as a close-up, explainer video, or research figure.
- **Interactive anatomy and tool demos.** Let viewers explore how simulated tissue responds when they grasp, press, or puncture it in the viewport.
- **Soft-body prototyping and debugging.** Model a flexible part or instrument in Blender, then simulate and test it in the same scene. Inspect contacts and pin placement, tune the setup, and replay the interaction as you iterate.

![A probe deforms an anatomical liver in Blender’s viewport with the SOFA Timeline panel open](docs/media/liver-viewport.jpg)

The preview and screenshot use liver geometry adapted from the OrganUI Liver model. The exterior was remeshed, reoriented, scaled, and shaded for the simulation. BodyParts3D, © The Database Center for Life Science licensed under CC Attribution 4.0 International. [Model source](https://github.com/organui/liver-3d/blob/main/public/models/LICENSE.txt) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

## License and credit

Copyright © 2026 Denis Cliofas and contributors. The add-on is released under [GPL-3.0-or-later](LICENSE). The SOFA runtime and optional plugins are separate downloads.

If you use SOFA for Blender in a video, paper, or demo, please credit **Denis Cliofas** and link to the project. See [CITATION.cff](CITATION.cff).
