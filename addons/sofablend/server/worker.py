# SPDX-License-Identifier: GPL-3.0-or-later
import mmap
import os
from pathlib import Path
import socket
import sys
from time import perf_counter
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from protocol import receive_message, send_message


def tetrahedralize(request, np):
    try:
        import pytetwild
    except ModuleNotFoundError as error:
        if error.name not in {"pytetwild", "pyvista"}:
            raise
        raise RuntimeError("Install pytetwild[all] in the Python environment selected in Add-on Preferences") from error
    vertices = np.asarray(request["vertices"], dtype=np.float64)
    origin = vertices.min(axis=0)
    diagonal = np.linalg.norm(vertices.max(axis=0) - origin)
    normalized = (vertices - origin) / diagonal
    triangles = np.asarray(request["triangles"], dtype=np.int32)
    positions, tets = pytetwild.tetrahedralize(
        normalized, triangles, edge_length_fac=request["edge_fraction"], optimize=True,
    )
    if not len(tets) or not np.isfinite(positions).all():
        raise ValueError("Tetrahedralization returned no usable volume")
    return {"vertices": (positions * diagonal + origin).tolist(), "tets": tets.tolist()}


def serve(stream):
    os.chdir(os.environ["SOFA_ROOT"])
    scene = None
    try:
        import numpy as np
        from server.cutting import CuttingScene

        send_message(stream, {"python": sys.version.split()[0], "pid": os.getpid()})
        request = receive_message(stream)
        if request["op"] == "stop":
            return
        if request["op"] == "check":
            import Sofa.Helper
            import SofaRuntime
            from server.scene_build import required_plugins

            for plugin in required_plugins(request.get("solver_mode", "DIRECT") != "DIRECT"):
                if not SofaRuntime.importPlugin(plugin):
                    raise RuntimeError(f"Could not load {plugin}. Check the SOFA build and its system dependencies.")
            send_message(stream, {"sofa_version": Sofa.Helper.GetVersion()})
            return
        if request["op"] == "tetrahedralize":
            send_message(stream, tetrahedralize(request, np))
            return
        if request["op"] == "import_gmsh":
            from server.gmsh_import import read_gmsh

            send_message(stream, read_gmsh(request["path"]))
            return
        if request["op"] == "refined_cut":
            from server.refined_cut import refined_cut

            send_message(stream, refined_cut(request))
            return
        scene = CuttingScene(request["scene"])
        with open(request["buffer"], "r+b") as file, mmap.mmap(file.fileno(), 0) as mapping:
            positions = np.ndarray((request["vertices"], 3), dtype="<f8", buffer=mapping)
            scene.write_positions(positions)
            send_message(stream, {"ok": True})
            while True:
                request = receive_message(stream)
                if request["op"] == "stop":
                    break
                start = perf_counter()
                iterations, changes, notices = scene.step(request["centers"], request["poses"], request["count"],
                                                          request["interaction"])
                solve_ms = (perf_counter() - start) * 1000
                added = scene.write_positions(positions)
                send_message(stream, {"solve_ms": solve_ms, "contact_iterations": iterations, "cuts": changes,
                                      "added": added, "cut_notices": notices})
    except EOFError:
        pass
    except Exception as error:
        traceback.print_exc()
        send_message(stream, {"error": f"{type(error).__name__}: {error}"})
    finally:
        if scene is not None:
            scene.close()


if __name__ == "__main__":
    port, token = sys.argv[1:]
    with socket.create_connection(("127.0.0.1", int(port)), timeout=10) as connection:
        connection.settimeout(None)
        with connection.makefile("rwb") as stream:
            send_message(stream, {"token": token})
            serve(stream)
