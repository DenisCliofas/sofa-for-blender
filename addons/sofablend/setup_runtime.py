# SPDX-License-Identifier: GPL-3.0-or-later
"""Install the official SOFA runtime for Automatic mode with Python 3.12."""
import os
from pathlib import Path
import sys


SOFA_VERSION = "26.06.00"
ARCHIVES = {
    "win32": ("SOFA_v26.06.00_Win64.zip", "b60889416a70e0f18638995ba53f1fadcdb1eef9c8a9936a1ed31f3523fca7b5"),
    "linux": ("SOFA_v26.06.00_Linux_Python3.12.zip", "2a5c80dd012a433c36bae11ed06df701eb447387b6d2657410b2ef76ff2e32be"),
}
CORE_PACKAGES = ("numpy==2.5.5", "scipy==1.18.1", "pybind11==2.12.0")


def sofa_bindings(root):
    return Path(root) / "plugins" / "SofaPython3" / "lib" / "python3" / "site-packages"


def runtime_environment(root):
    root = Path(root)
    plugin = root / "plugins" / "SofaPython3"
    env = os.environ.copy()
    env.pop("PYTHONHOME", None)
    env["SOFA_ROOT"] = str(root)
    env["SOFAPYTHON3_ROOT"] = str(plugin)
    env["PYTHONPATH"] = str(sofa_bindings(root))
    for variable in ("PATH", "LD_LIBRARY_PATH"):
        folders = [root / "bin", root / "lib", plugin / "bin", plugin / "lib"]
        env[variable] = os.pathsep.join([*map(str, folders), env.get(variable, "")]).rstrip(os.pathsep)
    return env


def install_directory():
    if sys.platform == "win32":
        data = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        data = Path(os.environ.get("XDG_DATA_HOME", ""))
        if not data.is_absolute():
            data = Path.home() / ".local" / "share"
    return data / "sofablend" / "runtime" / SOFA_VERSION


def installed_paths(installation, platform=sys.platform):
    executable = "Scripts/python.exe" if platform == "win32" else "bin/python"
    return installation / "python" / executable, installation / "sofa"


def managed_runtime_paths():
    if sys.platform not in ARCHIVES:
        return "", ""
    directory = install_directory()
    try:
        name = (directory / "active.txt").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return "", ""
    if not name.startswith("install-") or not name[8:].replace("_", "").isalnum():
        return "", ""
    python, root = installed_paths(directory / name)
    if python.is_file() and (sofa_bindings(root) / "Sofa").is_dir():
        return str(python), str(root)
    return "", ""


def check_python(python, root):
    import subprocess

    subprocess.run([str(python), "-c", "import Sofa.Core, SofaRuntime, numpy, scipy.linalg"], cwd=root,
                   env=runtime_environment(root), check=True, timeout=30)


def install(archive=None):
    import hashlib
    import platform
    import shutil
    import struct
    import subprocess
    import tempfile
    from urllib.request import urlopen

    if (sys.platform not in ARCHIVES or platform.machine().lower() not in {"amd64", "x86_64"}
            or struct.calcsize("P") != 8):
        raise RuntimeError("Automatic setup supports x64 Windows and Linux. Use Custom setup for other platforms.")
    if sys.version_info[:2] != (3, 12):
        raise RuntimeError("Run this script with 64-bit Python 3.12.")
    unzip = shutil.which("unzip") if sys.platform == "linux" else None
    if sys.platform == "linux" and not unzip:
        raise RuntimeError("Install unzip, then rerun setup. It preserves SOFA's shared-library links.")

    directory = install_directory().resolve()
    already_installed = managed_runtime_paths()
    if all(already_installed):
        try:
            check_python(*already_installed)
            return already_installed
        except (OSError, subprocess.SubprocessError):
            print("The current runtime failed its check. Installing a fresh copy.", flush=True)
    directory.mkdir(parents=True, exist_ok=True)
    installation = Path(tempfile.mkdtemp(prefix="install-", dir=directory))
    python, root = installed_paths(installation)
    archive_name, expected = ARCHIVES[sys.platform]
    try:
        with tempfile.TemporaryDirectory(prefix="extract-", dir=directory) as temporary:
            temporary = Path(temporary)
            if archive is None:
                archive = temporary / archive_name
                url = f"https://github.com/sofa-framework/sofa/releases/download/v{SOFA_VERSION}/{archive_name}"
                print(f"Downloading {archive_name}", flush=True)
                with urlopen(url, timeout=60) as source, archive.open("wb") as target:
                    shutil.copyfileobj(source, target)
            with archive.open("rb") as source:
                actual = hashlib.file_digest(source, "sha256").hexdigest()
            if actual != expected:
                raise RuntimeError(f"SHA-256 mismatch for {archive.name}. Use the official {archive_name}.")

            extracted = temporary / "release"
            print("Extracting verified SOFA runtime", flush=True)
            if unzip:
                subprocess.run([unzip, "-q", str(archive.resolve()), "-d", str(extracted)], check=True)
            else:
                shutil.unpack_archive(archive, extracted, "zip")
            candidates = [path for path in (extracted, *extracted.iterdir())
                          if (sofa_bindings(path) / "Sofa").is_dir()]
            if len(candidates) != 1:
                raise RuntimeError("Could not locate exactly one SofaPython3 runtime in the verified archive.")
            candidates[0].replace(root)

        print("Creating the SOFA Python environment", flush=True)
        subprocess.run([sys.executable, "-m", "venv", str(installation / "python")], check=True)
        subprocess.run([str(python), "-m", "pip", "install", "--only-binary=:all:", *CORE_PACKAGES], check=True)
        print("Checking SofaPython3 and the numerical libraries", flush=True)
        check_python(python, root)

        # Keep every published virtual environment at its original absolute path.
        marker = installation / "active.txt"
        marker.write_text(installation.name + "\n", encoding="ascii")
        marker.replace(directory / "active.txt")
    except BaseException:
        shutil.rmtree(installation, ignore_errors=True)
        raise
    return str(python), str(root)


def main():
    from argparse import ArgumentParser
    import subprocess

    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="Use a local copy of the official SOFA ZIP")
    args = parser.parse_args()
    try:
        python, root = install(args.archive)
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"SOFA setup failed: {error}\n")
    print(f"SOFA runtime ready for Automatic mode.\nSOFA folder: {root}\nSOFA Python: {python}")


if __name__ == "__main__":
    main()
