# SOFA for Blender

Run interactive SOFA soft-body simulations inside Blender.

[Download 0.6.0 RC 1](https://github.com/DenisCliofas/sofa-for-blender/releases/tag/v0.6.0-rc.1) · [Watch the liver showcase](https://github.com/DenisCliofas/sofa-for-blender/releases/download/v0.6.0-rc.1/sofa-for-blender-liver.mp4) · [User guide](docs/user-guide.md)

[![Animated liver demo showing probe contact and a refined cut. Open the full video.](docs/media/liver-preview.gif)](https://github.com/DenisCliofas/sofa-for-blender/releases/download/v0.6.0-rc.1/sofa-for-blender-liver.mp4)

## Requirements

Windows 64-bit is the quick-start setup below. This release candidate was tested with Blender 5.3 and SOFA 26.06 on Windows.

- [Blender 4.5 or later](https://www.blender.org/download/)
- [SOFA 26.06.00](https://github.com/sofa-framework/sofa/releases/tag/v26.06.00) with SofaPython3 included. On Windows, download `SOFA_v26.06.00_Win64.zip`.
- [64-bit Python 3.12](https://www.python.org/downloads/release/python-31210/) with pip and the Windows Python launcher
- [Microsoft Visual C++ Redistributable (x64)](https://aka.ms/vs/17/release/vc_redist.x64.exe)

## Install on Windows

### SOFA runtime

1. Install Blender, Python 3.12, and the Visual C++ Redistributable. Unzip the SOFA download to a permanent folder.
2. Open PowerShell and install the Python dependencies:

   ```powershell
   $venv = Join-Path $env:USERPROFILE "sofablend-python"
   py -3.12 -m venv $venv
   & "$venv\Scripts\python.exe" -m pip install numpy scipy pybind11==2.12.0
   Write-Output "$venv\Scripts\python.exe"
   ```

### Blender add-on

1. Download **`sofablend-0.6.0-rc.1.zip`** from the [release page](https://github.com/DenisCliofas/sofa-for-blender/releases/tag/v0.6.0-rc.1). In Blender, choose **Edit → Preferences → Get Extensions → ▼ → Install from Disk** and select the ZIP.
2. Go to **Preferences → Add-ons → SOFA for Blender**. Set **SOFA Runtime** to **Custom**. For **SOFA Folder**, choose the extracted folder containing `bin` and `plugins`. For **SOFA Python Executable**, use the path printed by PowerShell.
3. Click **Check SOFA Runtime**. In the 3D Viewport, press **N** and choose **SOFA → Sim → Create Demo Flap → Play**. Move the selected sphere down with **G**, then **Z**, to press the flap.

The demo uses the core setup above. See the [user guide](docs/user-guide.md) for optional dependencies, Linux or macOS setup, and development instructions.

## Features

- Simulate tetrahedral soft bodies with rigid colliders, pins, and attachments.
- Generate tet meshes with fTetWild or import them from Gmsh.
- Grab, poke, cut, melt, or puncture tissue in the viewport.
- Bake deformation or record changing topology for timeline playback and rendering.

## Use cases

- **Medical visualization and animation.** Show an organ deforming under a probe or tissue opening along a cut. Record the simulation, review it on Blender’s timeline, and render it as a close-up, explainer video, or research figure.
- **Interactive anatomy and tool demos.** Let viewers explore how simulated tissue responds when they grasp, press, or puncture it in the viewport.
- **Soft-body prototyping and debugging.** Model a flexible part or instrument in Blender, then simulate and test it in the same scene. Inspect contacts and pin placement, tune the setup, and replay the interaction as you iterate.

![A probe deforms an anatomical liver in Blender’s viewport with the SOFA Timeline panel open](docs/media/liver-viewport.jpg)

The preview and screenshot use liver geometry adapted from the OrganUI Liver model. The exterior was remeshed, reoriented, scaled, and shaded for the simulation. BodyParts3D, © The Database Center for Life Science licensed under CC Attribution 4.0 International. [Model source](https://github.com/organui/liver-3d/blob/main/public/models/LICENSE.txt) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

## License and credit

Copyright © 2026 Denis Cliofas and contributors. The add-on is released under [GPL-3.0-or-later](LICENSE). The SOFA runtime and optional plugins are separate downloads.

If you use SOFA for Blender in a video, paper, or demo, please credit **Denis Cliofas** and link to the project. See [CITATION.cff](CITATION.cff).
