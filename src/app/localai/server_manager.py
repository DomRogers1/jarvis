"""Start/stop the bundled llama-server (127.0.0.1 only) and talk to it."""
import ctypes
import json
import os
import shlex
import socket
import subprocess
import threading
import time
import http.client
import urllib.error
import urllib.request
from ctypes import wintypes
from pathlib import Path

from . import model_scan, paths

# --- Job object: the server dies with the app, even on a crash ------------
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD)]


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", _IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


_k32.CreateJobObjectW.restype = wintypes.HANDLE
_k32.OpenProcess.restype = wintypes.HANDLE


def _make_kill_on_close_job():
    job = _k32.CreateJobObjectW(None, None)
    info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    _k32.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info))
    return job


_JOB = _make_kill_on_close_job()


def _assign_to_job(pid: int):
    h = _k32.OpenProcess(0x0001 | 0x0100, False, pid)  # PROCESS_TERMINATE | PROCESS_SET_QUOTA
    if h:
        _k32.AssignProcessToJobObject(wintypes.HANDLE(_JOB), wintypes.HANDLE(h))
        _k32.CloseHandle(wintypes.HANDLE(h))


def physical_cores() -> int:
    """Physical CPU cores (not SMT threads). llama.cpp's default uses every logical
    thread, and on an 8-core/16-thread CPU that halved prompt speed for models that
    keep part of their weights in system RAM (Qwen4: 340 -> 731 tok/s at 8 threads)."""
    try:
        n = wintypes.DWORD(0)
        _k32.GetLogicalProcessorInformationEx(0, None, ctypes.byref(n))  # 0 = RelationProcessorCore
        buf = (ctypes.c_byte * n.value)()
        if not _k32.GetLogicalProcessorInformationEx(0, buf, ctypes.byref(n)):
            raise OSError
        count = off = 0
        while off < n.value:
            count += 1
            off += ctypes.c_uint32.from_buffer(buf, off + 4).value  # entry Size field
        if count:
            return count
    except (OSError, ValueError):
        pass
    return max(1, (os.cpu_count() or 2) // 2)


def _free_port(preferred: int) -> int:
    for port in (preferred, 0):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("no free port")


class ServerError(RuntimeError):
    pass


class LlamaServer:
    HOST = "127.0.0.1"  # never bind anything else

    def __init__(self, preferred_port: int = 8765):
        self.preferred_port = preferred_port
        self.port: int | None = None
        self.proc: subprocess.Popen | None = None
        self.model_id: str | None = None
        self.model_path: str | None = None
        self.args: list[str] = []
        self._lock = threading.RLock()
        self._log = None
        self.state = "stopped"  # stopped | loading | ready | error
        self.error = ""

    @property
    def exe(self) -> Path:
        return paths.engine_dir() / "llama-server.exe"

    @property
    def base_url(self) -> str:
        return f"http://{self.HOST}:{self.port}"

    def build_args(self, model_path: str, prof: dict) -> list[str]:
        a = [str(self.exe), "-m", model_path, "--host", self.HOST, "--port", str(self.port),
             "--ctx-size", str(int(prof.get("ctx") or 8192)),
             "--jinja", "--flash-attn", "on", "--parallel", "1",
             "--no-webui", "--offline", "--metrics"]
        ngl, cmoe = prof.get("n_gpu_layers", "auto"), prof.get("n_cpu_moe", "auto")
        if ngl == "auto" and cmoe == "auto":
            # Let llama.cpp pick GPU/CPU placement to fit VRAM. Its default 1 GiB safety
            # margin pushed whole layers to the CPU on a 16 GB card (Devstral: 17 vs 27 tok/s).
            a += ["--fit", "on", "--fit-target", str(int(prof.get("fit_margin_mib") or 256))]
        else:
            a += ["--fit", "off", "--n-gpu-layers", "999" if ngl == "auto" else str(int(ngl))]
            if cmoe != "auto" and int(cmoe) > 0:
                a += ["--n-cpu-moe", str(int(cmoe))]  # MoE expert tensors of N layers -> system RAM
        threads = prof.get("threads", "auto")
        a += ["--threads", str(physical_cores() if threads in ("auto", None, "") else int(threads))]
        ub = prof.get("ubatch")
        if ub not in ("auto", None, ""):
            a += ["--ubatch-size", str(int(ub))]
        kv = prof.get("kv_cache_type") or "f16"
        if kv != "f16":
            a += ["--cache-type-k", kv, "--cache-type-v", kv]
        mmproj = (prof.get("mmproj") or "").strip()
        if not (mmproj and Path(mmproj).is_file()):
            mmproj = model_scan.sibling_mmproj(model_path)  # auto-use an mmproj-*.gguf next to the model
        if mmproj and Path(mmproj).is_file():
            a += ["--mmproj", mmproj]  # enables vision for a multimodal model
        if prof.get("extra_args"):
            a += shlex.split(prof["extra_args"], posix=False)
        return a

    def start(self, model_id: str, model_path: str, prof: dict, timeout: float = 600) -> None:
        with self._lock:
            if self.proc and self.proc.poll() is None and self.model_id == model_id:
                return
            self.stop()
            if not self.exe.exists():
                raise ServerError(f"llama-server.exe not found in {self.exe.parent}")
            self.port = _free_port(self.preferred_port)
            self.args = self.build_args(model_path, prof)
            paths.LOGS.mkdir(parents=True, exist_ok=True)
            self._log = open(paths.LOGS / "llama-server.log", "w", encoding="utf-8", errors="replace")
            self._log.write("ARGS: " + subprocess.list2cmdline(self.args) + "\n\n")
            self._log.flush()
            env = {**os.environ, "LLAMA_OFFLINE": "1"}
            self.state, self.error = "loading", ""
            self.model_id, self.model_path = model_id, model_path
            self.proc = subprocess.Popen(self.args, cwd=str(self.exe.parent), env=env,
                                         stdout=self._log, stderr=subprocess.STDOUT,
                                         stdin=subprocess.DEVNULL,
                                         creationflags=subprocess.CREATE_NO_WINDOW)
            _assign_to_job(self.proc.pid)
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                self.state = "error"
                self.error = self.log_tail(30)
                raise ServerError("llama-server exited while loading:\n" + self.error)
            try:
                with urllib.request.urlopen(self.base_url + "/health", timeout=2) as r:
                    if r.status == 200:
                        self.state = "ready"
                        return
            except (urllib.error.URLError, OSError):
                pass
            time.sleep(0.5)
        self.stop()
        raise ServerError("Timed out waiting for the model to load")

    def stop(self) -> None:
        with self._lock:
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(10)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
            self.proc = None
            self.model_id = None
            self.state = "stopped"
            if self._log:
                self._log.close()
                self._log = None

    def is_ready(self) -> bool:
        return bool(self.proc and self.proc.poll() is None and self.state == "ready")

    def log_tail(self, n=40) -> str:
        try:
            lines = (paths.LOGS / "llama-server.log").read_text("utf-8", errors="replace").splitlines()
            return "\n".join(lines[-n:])
        except OSError:
            return ""

    def stream_chat(self, messages: list[dict], params: dict, cancel: threading.Event):
        """Yields ("content"|"reasoning", text) and finally ("done", timings)."""
        body = {"messages": messages, "stream": True,
                "temperature": params.get("temperature", 0.7), "top_p": params.get("top_p", 0.95),
                "timings_per_token": False, "cache_prompt": True}
        req = urllib.request.Request(self.base_url + "/v1/chat/completions",
                                     data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        timings = {}
        try:
            with urllib.request.urlopen(req, timeout=600) as resp:
                for raw in resp:
                    if cancel.is_set():
                        break
                    line = raw.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except ValueError:
                        continue
                    if "error" in chunk:
                        raise ServerError(chunk["error"].get("message", str(chunk["error"])))
                    if chunk.get("timings"):
                        timings = chunk["timings"]
                    for ch in chunk.get("choices", []):
                        d = ch.get("delta") or {}
                        if d.get("reasoning_content"):
                            yield "reasoning", d["reasoning_content"]
                        if d.get("content"):
                            yield "content", d["content"]
        except urllib.error.HTTPError as e:
            # A 4xx/5xx from llama-server. The useful reason is in the body (a JSON
            # {"error": {"message": ...}}), not e.reason ("Bad Request"). The common
            # case is a prompt that overflows ctx — give a clear, actionable message.
            if cancel.is_set():
                yield "done", timings
                return
            detail = ""
            try:
                raw = e.read().decode("utf-8", errors="replace")
                try:
                    detail = (json.loads(raw).get("error") or {}).get("message", "") or raw
                except ValueError:
                    detail = raw
            except Exception:
                detail = str(getattr(e, "reason", "") or "")
            if e.code == 400 and "context size" in detail.lower():
                raise ServerError(
                    "This is too large for the model's context window. If you attached files, "
                    "unzip the archive and pin the folder (the folder button) so Jarvis reads "
                    "files on demand, or attach fewer files — a single message over the limit "
                    "won't fit in a new chat either. Otherwise, start a new chat to continue.") from e
            raise ServerError(f"The model server rejected the request: {detail or e}".strip()) from e
        except urllib.error.URLError as e:
            if cancel.is_set():
                yield "done", timings
                return
            raise ServerError(f"Could not reach the model server: {getattr(e, 'reason', e)}") from e
        except (OSError, http.client.IncompleteRead) as e:
            # The stream was cut (WinError 10054 reset, timeout, short read). The
            # usual cause is a prompt that filled the context window. Surface a
            # clear message instead of letting the reply die silently.
            if cancel.is_set():
                yield "done", timings
                return
            raise ServerError(
                "The model connection dropped mid-reply — the conversation may have filled the "
                "model's context window. Pin a folder instead of attaching large files, send a "
                "shorter message, or start a new chat.") from e
        yield "done", timings
