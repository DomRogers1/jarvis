"""App-side manager for the voice-input sidecar.

Spawns voice_service.py in the project venv, streams its JSON events, and:
 - forwards transcripts to the UI (which sends them like typed messages),
 - on wake word, interrupts any in-progress reply/speech (barge-in),
 - exposes push-to-talk + device listing + live reconfigure.
The frozen app has none of the audio/ML deps itself; they live in the venv.
"""
import json
import logging
import subprocess
import threading

from . import paths

log = logging.getLogger("localai")
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class VoiceInput:
    def __init__(self, settings):
        self._settings = settings
        self._api = None
        self._proc = None
        self._reader = None
        self._lock = threading.Lock()

    def set_api(self, api):
        self._api = api

    # --- config -----------------------------------------------------------
    def _cfg(self) -> dict:
        v = self._settings.get("voice_in") or {}
        return {
            "wake_enabled": v.get("wake_enabled", True),
            "wake_word": v.get("wake_word", "hey_jarvis"),
            "wake_threshold": v.get("wake_threshold", 0.5),
            "whisper_model": v.get("whisper_model", "base"),
            "whisper_dir": str(paths.whisper_dir()),
            "device_index": v.get("device_index"),
            "ptt_hotkey": v.get("ptt_hotkey", "f8"),
            "barge_in": v.get("barge_in", True),
            "end_silence_ms": v.get("end_silence_ms", 800),
        }

    # --- lifecycle --------------------------------------------------------
    def start(self):
        if not self._settings.get("voice_in", "enabled", False):
            return
        with self._lock:
            if self._proc and self._proc.poll() is None:
                return
            if not paths.VENV_PY.exists():
                self._emit("voice_status", state="error", message="Voice needs the project venv (not found).")
                return
            try:
                self._proc = subprocess.Popen(
                    [str(paths.VENV_PY), str(paths.voice_service_script())],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    text=True, bufsize=1, encoding="utf-8", creationflags=_NOWIN)
            except Exception as e:
                self._emit("voice_status", state="error", message=f"Voice failed to start: {e}")
                return
            self._proc.stdin.write(json.dumps(self._cfg()) + "\n")
            self._proc.stdin.flush()
            self._reader = threading.Thread(target=self._read, daemon=True)
            self._reader.start()
            self._emit("voice_status", state="starting")

    def stop(self):
        with self._lock:
            p, self._proc = self._proc, None
        if p and p.poll() is None:
            try:
                p.stdin.write(json.dumps({"cmd": "stop"}) + "\n")
                p.stdin.flush()
            except Exception:
                pass
            try:
                p.wait(timeout=3)
            except Exception:
                p.kill()

    def reconfigure(self):
        """Called when voice_in settings change: restart if on, stop if off."""
        self.stop()
        if self._settings.get("voice_in", "enabled", False):
            self.start()
        else:
            self._emit("voice_status", state="off")

    def is_running(self) -> bool:
        return bool(self._proc and self._proc.poll() is None)

    # --- push-to-talk -----------------------------------------------------
    def ptt(self, down: bool):
        self._send({"cmd": "ptt_start" if down else "ptt_stop"})

    def listen(self):
        """Open the mic for one utterance without the wake word (continuous mode)."""
        self._send({"cmd": "listen"})

    def _send(self, obj):
        p = self._proc
        if p and p.poll() is None:
            try:
                p.stdin.write(json.dumps(obj) + "\n")
                p.stdin.flush()
            except Exception:
                pass

    # --- event pump -------------------------------------------------------
    def _read(self):
        p = self._proc
        if not p:
            return
        for line in p.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            self._dispatch(ev)

    def _dispatch(self, ev):
        t = ev.get("type")
        if t == "ready":
            self._emit("voice_status", state="ready", device=ev.get("device"),
                       wake=ev.get("wake"), model=ev.get("model"))
        elif t == "wake":
            if self._settings.get("voice_in", "barge_in", True) and self._api:
                try:
                    if self._api._busy or (self._api._tts and self._api._tts.is_speaking()):
                        self._api.stop()      # barge-in: stop the reply/speech
                except Exception:
                    pass
            self._emit("voice_status", state="wake")
        elif t == "listening":
            self._emit("voice_status", state="listening")
        elif t == "transcript":
            text = (ev.get("text") or "").strip()
            if text and self._api is not None:
                self._api._voice_pending = True   # mark the coming send() as voice-originated
            self._emit("voice_transcript", text=text)
            self._emit("voice_status", state="ready")
        elif t == "error":
            self._emit("voice_status", state="error", message=ev.get("message", ""))
        elif t == "info":
            log.info("voice: %s", ev.get("message", ""))

    def _emit(self, kind, **payload):
        if self._api:
            try:
                self._api._emit(kind, **payload)
            except Exception:
                pass
