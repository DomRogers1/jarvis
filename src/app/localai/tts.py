"""Piper text-to-speech: offline, CPU-only, so it never competes with the LLM
for GPU/VRAM.

Piper runs from the project venv as a subprocess (the standalone Windows binary
ships a broken phonemizer). Each sentence is synthesized to a temp WAV and played
with winsound. Playback is interruptible — stop()/barge-in sets a flag the worker
checks while each clip plays, and purges the current sound.
"""
import logging
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import wave
import winsound

from . import paths

log = logging.getLogger("localai")

_SAMPLE = "Hello, I'm Jarvis. This is how this voice sounds."
_SENT_RE = re.compile(r"[^.!?\n]+[.!?]*", re.S)


def _pretty(stem: str) -> str:
    # "en_US-amy-medium" -> "Amy (en US, medium)"
    try:
        locale, name, quality = stem.split("-", 2)
        return f"{name.replace('_', ' ').title()} ({locale.replace('_', ' ')}, {quality})"
    except ValueError:
        return stem


def list_voices() -> list[dict]:
    d = paths.piper_voices_dir()
    if not d.exists():
        return []
    return [{"id": p.stem, "name": _pretty(p.stem), "path": str(p)} for p in sorted(d.glob("*.onnx"))]


def _sentences(text: str) -> list[str]:
    text = re.sub(r"```.*?```", " . ", text, flags=re.S)   # don't read code blocks aloud
    text = re.sub(r"`[^`]*`", " ", text)                   # or inline code
    text = re.sub(r"[*_#>|~]", "", text)                   # strip markdown punctuation
    parts = [s.strip() for s in _SENT_RE.findall(text) if s.strip()]
    return parts or ([text.strip()] if text.strip() else [])


class PiperTTS:
    def __init__(self, settings):
        self._settings = settings
        self._q: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._worker = None
        self._lock = threading.Lock()

    # --- public -----------------------------------------------------------
    def speak(self, text: str, voice_id: str = None, speed: float = None) -> bool:
        cfg = self._settings.get("voice_out") or {}
        voice = self._voice_path(voice_id or cfg.get("voice"))
        if not voice:
            return False
        speed = speed if speed is not None else cfg.get("speed", 1.0)
        self._stop.clear()
        for s in _sentences(text):
            self._q.put((s, voice, float(speed or 1.0)))
        self._ensure_worker()
        return True

    def preview(self, voice_id: str, speed: float = 1.0) -> bool:
        self.stop()
        time.sleep(0.05)
        return self.speak(_SAMPLE, voice_id, speed)

    def stop(self) -> None:
        with self._lock:
            self._stop.set()
            while not self._q.empty():
                try:
                    self._q.get_nowait()
                except queue.Empty:
                    break
            try:
                winsound.PlaySound(None, winsound.SND_PURGE)
            except Exception:
                pass

    def is_speaking(self) -> bool:
        return (not self._q.empty()) or bool(self._worker and self._worker.is_alive() and not self._stop.is_set())

    # --- internals --------------------------------------------------------
    def _ensure_worker(self):
        if self._worker and self._worker.is_alive():
            return
        self._worker = threading.Thread(target=self._run, name="tts", daemon=True)
        self._worker.start()

    def _voice_path(self, voice_id):
        voices = list_voices()
        if not voices:
            return None
        if voice_id:
            match = next((v for v in voices if v["id"] == voice_id), None)
            if match:
                return match["path"]
        return voices[0]["path"]

    def _run(self):
        while True:
            try:
                text, voice, speed = self._q.get(timeout=0.3)
            except queue.Empty:
                return
            if self._stop.is_set():
                continue
            try:
                wav = self._synth(text, voice, speed)
                if wav:
                    self._play(wav)
                    try:
                        os.remove(wav)
                    except OSError:
                        pass
            except Exception:
                log.debug("tts failed", exc_info=True)

    def _synth(self, text, voice, speed):
        length_scale = max(0.3, min(3.0, 1.0 / max(0.3, float(speed or 1.0))))  # speed is inverse of length
        fd, out = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        cmd = [str(paths.VENV_PY), "-m", "piper", "-m", voice, "-f", out, "--length_scale", f"{length_scale:.3f}"]
        p = subprocess.run(cmd, input=text.encode("utf-8"), capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if p.returncode != 0 or not os.path.exists(out) or os.path.getsize(out) < 128:
            log.debug("piper rc=%s err=%s", p.returncode, p.stderr.decode("utf-8", "replace")[-300:])
            return None
        return out

    def _play(self, wav):
        if self._stop.is_set():
            return
        winsound.PlaySound(wav, winsound.SND_FILENAME | winsound.SND_ASYNC)
        try:
            with wave.open(wav) as w:
                dur = w.getnframes() / float(w.getframerate() or 22050)
        except Exception:
            dur = 2.0
        end = time.time() + dur + 0.15
        while time.time() < end:
            if self._stop.is_set():
                try:
                    winsound.PlaySound(None, winsound.SND_PURGE)
                except Exception:
                    pass
                return
            time.sleep(0.03)
