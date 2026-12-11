# Install the SOFA runtime

The runtime setup script supports 64-bit Windows and Linux on x86-64. Install **64-bit Python 3.12** first. On Windows, install the [Microsoft Visual C++ Redistributable (x64)](https://aka.ms/vs/17/release/vc_redist.x64.exe). On Linux, install `unzip` and check the [SOFA system dependencies](https://github.com/sofa-framework/sofa/releases/tag/v26.06.00#required-dependencies-).

1. Save [setup_runtime.py](../addons/sofablend/setup_runtime.py) to your computer.
2. From the folder containing the script, run `py -3.12 setup_runtime.py` on Windows or `python3.12 setup_runtime.py` on Linux. The script verifies the SOFA 26.06 download and sets up a dedicated Python environment in your user data folder. If you already downloaded the corresponding official ZIP, add `--archive path/to/file.zip`.
3. Install the add-on ZIP through **Edit → Preferences → Get Extensions → Install from Disk**. In **Add-ons → SOFA for Blender**, leave **SOFA Runtime** on **Automatic** and click **Check SOFA Runtime**.
4. In the 3D Viewport, press **N**, then choose **SOFA → Sim → Create Demo Flap → Play**. Press **G**, then **Z**, and lower the selected sphere to press the flap.

For another SOFA build or Python environment, use **Custom** in the add-on preferences. Select the extracted SOFA folder containing `bin` and `plugins`, and the Python executable that matches its SofaPython3 bindings. Install `numpy`, `scipy`, and `pybind11==2.12.0` into that environment, then click **Check SOFA Runtime**.

See the [user guide](user-guide.md#optional-features) for tetrahedralization, Gmsh import, and refined cutting dependencies.
