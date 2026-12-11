# SPDX-License-Identifier: GPL-3.0-or-later
import os
from pathlib import Path


def sofa_bindings(root):
    return Path(root) / "plugins" / "SofaPython3" / "lib" / "python3" / "site-packages"


def workspace_runtime_paths():
    package = Path(__file__).resolve().parent
    if package.parent.name != "addons":
        return "", ""

    local = package.parent.parent / ".local"
    executable = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    python = local / "sofa-python" / executable
    releases = local / "sofa"
    roots = [root for root in (releases, *releases.glob("SOFA_*"))
             if (sofa_bindings(root) / "Sofa").is_dir()]
    python_path = str(python) if python.is_file() else ""
    sofa_root = str(roots[0]) if len(roots) == 1 else ""
    return python_path, sofa_root


def automatic_runtime_paths():
    python = os.environ.get("SOFABLEND_PYTHON")
    root = os.environ.get("SOFA_ROOT")
    if python and root:
        return python, root
    local_python, local_root = workspace_runtime_paths()
    return python or local_python, root or local_root


def meshrefinement_path():
    custom = os.environ.get("SOFABLEND_MESHREFINEMENT")
    if custom:
        path = Path(custom).expanduser()
        if not path.is_file():
            raise ValueError("SOFABLEND_MESHREFINEMENT must point to the MeshRefinement library")
        return str(path.resolve())
    package = Path(__file__).resolve().parent
    if os.name == "nt" and package.parent.name == "addons":
        path = package.parent.parent / ".local" / "vendor-meshrefinement" / "MeshRefinement.dll"
        if path.is_file():
            return str(path)
    return ""
