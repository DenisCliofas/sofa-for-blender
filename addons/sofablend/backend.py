# SPDX-License-Identifier: GPL-3.0-or-later
import json
import mmap
import os
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import time

import numpy as np

from .protocol import encode_message, receive_message, send_message
from .runtime import sofa_bindings

if os.name == "nt":
    import _winapi


class Backend:
    def __init__(self, python, root):
        if not python or not Path(python).is_file():
            raise ValueError("Choose the SOFA Python executable in Add-on Preferences")
        if not root:
            raise ValueError("Choose the extracted SOFA folder in Add-on Preferences")
        root = Path(root).resolve()
        plugin = root / "plugins" / "SofaPython3"
        bindings = sofa_bindings(root)
        if not (bindings / "Sofa").is_dir():
            raise ValueError(f"SofaPython3 bindings are missing under {bindings}")

        self.process = self.connection = self.stream = self.mapping = None
        self.worker_handle = None
        self.step_request = None
        self.step_reply = bytearray()
        self.directory = tempfile.TemporaryDirectory(prefix="sofablend-")
        directory = Path(self.directory.name)
        self.log = directory / "worker.log"
        self.buffer_path = directory / "vertices"
        self.vertex_count = 0
        env = os.environ.copy()
        env.pop("PYTHONHOME", None)
        env["SOFA_ROOT"] = str(root)
        env["SOFAPYTHON3_ROOT"] = str(plugin)
        env["PYTHONPATH"] = str(bindings)
        for variable in ("PATH", "LD_LIBRARY_PATH"):
            env[variable] = os.pathsep.join(
                [str(root / "bin"), str(root / "lib"), str(plugin / "bin"), str(plugin / "lib"),
                 env.get(variable, "")]
            ).rstrip(os.pathsep)

        try:
            with socket.socket() as listener, self.log.open("wb") as log:
                listener.bind(("127.0.0.1", 0))
                listener.listen(1)
                listener.settimeout(0.2)
                token = secrets.token_hex(24)
                worker = Path(__file__).resolve().parent / "server" / "worker.py"
                self.process = subprocess.Popen(
                    [python, "-u", str(worker), str(listener.getsockname()[1]), token],
                    cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
                deadline = time.monotonic() + 10
                while self.connection is None:
                    try:
                        self.connection, _ = listener.accept()
                    except TimeoutError:
                        if self.process.poll() is not None or time.monotonic() >= deadline:
                            raise RuntimeError("SOFA worker failed to connect") from None
            self.connection.settimeout(15)
            self.stream = self.connection.makefile("rwb")
            if receive_message(self.stream).get("token") != token:
                raise RuntimeError("Invalid SOFA worker handshake")
            worker_info = self._reply()
            self.python_version = worker_info["python"]
            if os.name == "nt" and worker_info["pid"] != self.process.pid:
                # A Windows virtual environment may launch Python in a child process.
                self.worker_handle = _winapi.OpenProcess(0x0001 | _winapi.SYNCHRONIZE, False, worker_info["pid"])
        except Exception as error:
            problem = self._failure(error)
            self.stop()
            raise problem from error

    def _failure(self, error):
        try:
            with self.log.open("rb") as log:
                log.seek(max(0, self.log.stat().st_size - 2500))
                tail = log.read().decode("utf-8", errors="replace").strip()
        except OSError:
            tail = ""
        return RuntimeError(f"{error}\n{tail}" if tail else str(error))

    def _reply(self):
        reply = receive_message(self.stream)
        if "error" in reply:
            raise RuntimeError(reply["error"])
        return reply

    def _request(self, message):
        try:
            send_message(self.stream, message)
            return self._reply()
        except (OSError, EOFError, RuntimeError) as error:
            raise self._failure(error) from error

    def build(self, spec):
        self.vertex_count = sum(len(body["vertices"]) + len(body["render_vertices"]) for body in spec["bodies"])
        with self.buffer_path.open("w+b") as file:
            file.truncate(self.vertex_count * 3 * np.dtype("<f8").itemsize)
            self.mapping = mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ)
        self._request({"op": "build", "scene": spec, "buffer": str(self.buffer_path),
                       "vertices": self.vertex_count})

    def tetrahedralize(self, vertices, triangles, edge_fraction):
        self.connection.settimeout(120)
        reply = self._request({
            "op": "tetrahedralize", "vertices": vertices, "triangles": triangles,
            "edge_fraction": edge_fraction,
        })
        return np.asarray(reply["vertices"], dtype=np.float64), np.asarray(reply["tets"], dtype=np.int64)

    def import_gmsh(self, path):
        self.connection.settimeout(120)
        return self._request({"op": "import_gmsh", "path": str(path)})

    def refined_cut(self, vertices, tets, axis, fraction, gap, plugin):
        self.connection.settimeout(120)
        return self._request({"op": "refined_cut", "vertices": vertices, "tets": tets, "axis": axis,
                              "fraction": fraction, "gap": gap, "plugin": plugin})

    def begin_step(self, centers, poses, count, interaction, *, background=False):
        message = {"op": "step", "centers": centers, "poses": poses, "count": count, "interaction": interaction}
        try:
            if background:
                self.step_request = memoryview(encode_message(message))
                self.connection.setblocking(False)
                self.step_ready()
            else:
                send_message(self.stream, message)
        except OSError as error:
            raise self._failure(error) from error

    def step_ready(self):
        if self.step_reply.endswith(b"\n"):
            return True
        # The worker sends one reply per request. Consume only bounded, non-blocking
        # socket chunks so even a partial topology reply yields to Blender.
        chunk_size = 256 * 1024
        try:
            if self.step_request:
                sent = self.connection.send(self.step_request[:chunk_size])
                if sent == 0:
                    raise EOFError("SOFA worker connection closed")
                self.step_request = self.step_request[sent:]
                if self.step_request:
                    return False
            data = self.connection.recv(chunk_size)
            if not data:
                raise EOFError("SOFA worker connection closed")
            self.step_reply.extend(data)
        except BlockingIOError:
            return False
        except (EOFError, OSError) as error:
            raise self._failure(error) from error
        return self.step_reply.endswith(b"\n")

    def finish_step(self):
        try:
            if self.step_request is None:
                reply = self._reply()
            else:
                reply = json.loads(self.step_reply)
                self.step_request = None
                self.step_reply.clear()
                self.connection.settimeout(15)
                if "error" in reply:
                    raise RuntimeError(reply["error"])
        except (OSError, EOFError, RuntimeError, ValueError) as error:
            raise self._failure(error) from error
        positions = np.ndarray((self.vertex_count, 3), dtype="<f8", buffer=self.mapping).copy()
        return positions, reply

    def terminate_worker(self):
        if self.worker_handle is None:
            self.process.kill()
        elif _winapi.WaitForSingleObject(self.worker_handle, 0) == _winapi.WAIT_TIMEOUT:
            try:
                _winapi.TerminateProcess(self.worker_handle, 1)
            except PermissionError:
                if _winapi.WaitForSingleObject(self.worker_handle, 0) != _winapi.WAIT_OBJECT_0:
                    raise

    def stop(self, *, cancel=False):
        cancel = cancel or self.step_request is not None
        if cancel and self.process is not None and self.process.poll() is None:
            self.terminate_worker()
        self.step_request = None
        self.step_reply.clear()
        if self.stream is not None:
            try:
                if not cancel:
                    send_message(self.stream, {"op": "stop"})
            except OSError:
                pass
            self.stream.close()
            self.stream = None
        if self.connection is not None:
            self.connection.close()
            self.connection = None
        if self.process is not None:
            try:
                self.process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.terminate_worker()
                self.process.wait()
            self.process = None
        if self.worker_handle is not None:
            _winapi.CloseHandle(self.worker_handle)
            self.worker_handle = None
        if self.mapping is not None:
            self.mapping.close()
            self.mapping = None
        self.directory.cleanup()
