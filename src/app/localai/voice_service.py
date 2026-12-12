"""Jarvis voice-input sidecar — runs in the project venv, NOT the frozen app.

Streams the microphone, detects the wake word (openWakeWord) and/or push-to-talk,
records the utterance, transcribes it with faster-whisper (GPU, CPU fallback), and
prints JSON events on stdout. Commands arrive as JSON lines on stdin. Fully offline.

Protocol
  stdout events (one JSON per line):
    {"type":"ready","device":"cuda","wake":true,"model":"base"}
    {"type":"wake","score":0.73}        wake word heard
    {"type":"listening"}                started recording an utterance
    {"type":"transcript","text":"..."}  finished (text may be empty)
    {"type":"info"|"error","message":"..."}
  stdin commands (one JSON per line):
    first line = initial config dict
    {"cmd":"ptt_start"} / {"cmd":"ptt_stop"} / {"cmd":"stop"} / {"cmd":"config","config":{...}}

Run modes:
  (default)       run the listener (config = first stdin line)
  --list-devices  print input devices as JSON and exit
"""
import argparse
import glob
import json
import os
import site
import sys
import threading
import time

SR = 16000
FRAME = 1280  # 80 ms at 16 kHz


def emit(**obj):
    try:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()
    except Exception:
        pass


def _add_cuda_dlls():
    """Let ctranslate2 (CUDA 12 build) find the pip-provided cuBLAS/cuDNN/runtime DLLs."""
    for base in site.getsitepackages():
        for d in glob.glob(os.path.join(base, "nvidia", "*", "bin")):
            try:
                os.add_dll_directory(d)
            except OSError:
                pass
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")


def stdin_lines():
    """Yield stdin lines without ever leaving a blocking read pending.

    On Windows, while one thread sits in a synchronous ReadFile on the stdin pipe,
    GetFileType() on that handle blocks — and every DLL's C runtime calls it when
    the DLL loads. A blocked stdin reader therefore froze the numpy/PortAudio
    imports (~70 s) and would stall CUDA libs loaded lazily on first transcription.
    So poll the pipe with PeekNamedPipe and only read bytes that are already there.
    Ends (returns) when the pipe closes, i.e. the app went away.
    """
    if sys.stdin is None:
        return
    if sys.stdin.isatty() or sys.platform != "win32":
        for line in sys.stdin:        # interactive/manual run: plain blocking reads are fine
            yield line.rstrip("\r\n")
        return
    import ctypes
    import msvcrt
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    fd = sys.stdin.fileno()
    handle = wintypes.HANDLE(msvcrt.get_osfhandle(fd))
    avail = wintypes.DWORD()
    buf = b""
    while True:
        if not k32.PeekNamedPipe(handle, None, 0, None, ctypes.byref(avail), None):
            if buf:
                yield buf.decode("utf-8", "replace")
            return                     # pipe closed
        if avail.value:
            chunk = os.read(fd, avail.value)
            if not chunk:
                return
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                yield line.decode("utf-8", "replace").rstrip("\r")
        else:
            time.sleep(0.05)


def list_devices():
    import sounddevice as sd
    default_in = sd.default.device[0] if isinstance(sd.default.device, (list, tuple)) else None
    out = []
    for i, d in enumerate(sd.query_devices()):
        if d.get("max_input_channels", 0) > 0:
            out.append({"index": i, "name": d["name"], "default": (i == default_in)})
    return out


class Service:
    def __init__(self, cfg):
        self.cfg = cfg
        self.ptt = False
        self.listen_now = False
        self.stop_flag = False
        self.whisper = None
        self.oww = None
        self.device = "cpu"

    # -- stdin command loop -------------------------------------------------
    def stdin_loop(self, lines):
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                cmd = json.loads(line)
            except ValueError:
                continue
            c = cmd.get("cmd")
            if c == "ptt_start":
                self.ptt = True
            elif c == "ptt_stop":
                self.ptt = False
            elif c == "listen":
                self.listen_now = True   # continuous mode: capture one follow-up, no wake word
            elif c == "config":
                self.cfg.update(cmd.get("config") or {})
            elif c == "stop":
                self.stop_flag = True
                return
        self.stop_flag = True  # stdin closed: the app is gone, so don't linger as an orphan

    # -- optional global push-to-talk hotkey --------------------------------
    def setup_hotkey(self):
        key = (self.cfg.get("ptt_hotkey") or "").strip()
        if not key:
            return
        try:
            import keyboard
            keyboard.on_press_key(key, lambda e: setattr(self, "ptt", True), suppress=False)
            keyboard.on_release_key(key, lambda e: setattr(self, "ptt", False), suppress=False)
            emit(type="info", message=f"push-to-talk hotkey: hold '{key}'")
        except Exception as e:
            emit(type="info", message=f"global hotkey unavailable ({e!r}); use the mic button"[:200])

    # -- model loading ------------------------------------------------------
    def load(self):
        root = self.cfg.get("whisper_dir") or r"C:\LocalAI\voices\whisper"
        size = self.cfg.get("whisper_model", "base")
        emit(type="loading", message=f"loading Whisper ({size})")
        from faster_whisper import WhisperModel
        try:
            self.whisper = WhisperModel(size, device="cuda", compute_type="int8", download_root=root)
            self.device = "cuda"
        except Exception as e:
            emit(type="info", message=f"whisper CUDA unavailable, using CPU: {e!r}"[:200])
            self.whisper = WhisperModel(size, device="cpu", compute_type="int8", download_root=root)
            self.device = "cpu"
        if self.cfg.get("wake_enabled", True):
            try:
                from openwakeword.model import Model
                self.oww = Model(wakeword_models=[self.cfg.get("wake_word", "hey_jarvis")],
                                 inference_framework="onnx")
            except Exception as e:
                emit(type="error", message=f"wake word failed to load: {e!r}"[:200])
                self.oww = None
        emit(type="ready", device=self.device, wake=bool(self.oww), model=size)

    # -- main capture loop --------------------------------------------------
    def run(self):
        emit(type="info", message="run: importing audio libs")
        import numpy as np
        import sounddevice as sd
        emit(type="info", message="run: audio libs ready")
        self.load()
        self.setup_hotkey()
        import queue
        aq = queue.Queue()

        def cb(indata, frames, t, status):
            aq.put(bytes(indata))

        wake_word = self.cfg.get("wake_word", "hey_jarvis")
        threshold = float(self.cfg.get("wake_threshold", 0.5))
        speech_rms = float(self.cfg.get("speech_rms", 350))
        end_silence = int(self.cfg.get("end_silence_ms", 800))
        max_bytes = SR * 2 * int(self.cfg.get("max_seconds", 15))

        recording = False
        ptt_started = False
        buf = bytearray()
        silence_ms = speech_ms = 0

        try:
            stream = sd.RawInputStream(samplerate=SR, blocksize=FRAME, dtype="int16",
                                       channels=1, device=self.cfg.get("device_index"), callback=cb)
        except Exception as e:
            emit(type="error", message=f"could not open microphone: {e!r}"[:200])
            return

        with stream:
            while not self.stop_flag:
                try:
                    chunk = aq.get(timeout=0.2)
                except queue.Empty:
                    # PTT may have been pressed during silence
                    if self.ptt and not recording:
                        recording, ptt_started, buf, silence_ms, speech_ms = True, True, bytearray(), 0, 0
                        emit(type="listening")
                    continue
                samples = np.frombuffer(chunk, dtype=np.int16)
                rms = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2)) + 1e-6)

                if not recording:
                    if self.listen_now:
                        self.listen_now = False
                        recording, ptt_started = True, False
                        buf, silence_ms, speech_ms = bytearray(), 0, 0
                        emit(type="listening")
                    elif self.ptt:
                        recording, ptt_started = True, True
                        buf, silence_ms, speech_ms = bytearray(), 0, 0
                        emit(type="listening")
                    elif self.oww is not None:
                        try:
                            score = float(self.oww.predict(samples).get(wake_word, 0.0))
                        except Exception:
                            score = 0.0
                        if score >= threshold:
                            recording, ptt_started = True, False
                            buf, silence_ms, speech_ms = bytearray(), 0, 0
                            emit(type="wake", score=round(score, 3))
                            emit(type="listening")
                    continue

                # recording
                buf += chunk
                if rms >= speech_rms:
                    speech_ms += 80
                    silence_ms = 0
                else:
                    silence_ms += 80
                end = False
                if ptt_started:
                    end = not self.ptt                          # released the key/button
                elif speech_ms >= 300 and silence_ms >= end_silence:
                    end = True                                  # natural pause after speech
                if len(buf) >= max_bytes:
                    end = True
                if end:
                    recording = False
                    self.transcribe(bytes(buf))
                    if self.oww is not None:
                        try:
                            self.oww.reset()
                        except Exception:
                            pass
        emit(type="info", message="stopped")

    def transcribe(self, raw):
        import numpy as np
        if len(raw) < int(SR * 2 * 0.3):     # < 0.3 s captured
            emit(type="transcript", text="")
            return
        audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        try:
            lang = self.cfg.get("language") or None
            segs, _ = self.whisper.transcribe(audio, beam_size=1, language=lang)
            text = " ".join(s.text for s in segs).strip()
        except Exception as e:
            emit(type="error", message=f"transcribe failed: {e!r}"[:200])
            return
        emit(type="transcript", text=text)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list-devices", action="store_true")
    args, _ = ap.parse_known_args()
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass
    if args.list_devices:
        try:
            print(json.dumps(list_devices()))
        except Exception as e:
            print(json.dumps({"error": repr(e)}))
        return
    emit(type="info", message="sidecar booted, loading CUDA libs")
    _add_cuda_dlls()
    emit(type="info", message="waiting for config")
    lines = stdin_lines()
    first = next(lines, "")
    emit(type="info", message=f"config received ({len(first)} chars)")
    try:
        cfg = json.loads(first) if first.strip() else {}
    except ValueError:
        cfg = {}
    svc = Service(cfg)
    threading.Thread(target=svc.stdin_loop, args=(lines,), daemon=True).start()
    try:
        svc.run()
    except Exception as e:
        emit(type="error", message=f"voice service crashed: {e!r}"[:300])


if __name__ == "__main__":
    main()
