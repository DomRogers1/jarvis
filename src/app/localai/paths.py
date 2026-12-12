"""Filesystem locations. Everything the app stores lives under HOME/data."""
import os
import sys
from pathlib import Path

HOME = Path(os.environ.get("LOCALAI_HOME", r"C:\LocalAI"))
DATA = HOME / "data"
LOGS = DATA / "logs"
DEFAULT_MODELS_DIR = HOME / "models"
VENV_PY = HOME / ".venv" / "Scripts" / "python.exe"  # used for optional CPU sidecars (Piper TTS, etc.)

FROZEN = getattr(sys, "frozen", False)


def app_dir() -> Path:
    """Folder containing LocalAI.exe (frozen) or the source tree root."""
    if FROZEN:
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def ui_dir() -> Path:
    if FROZEN:
        return Path(getattr(sys, "_MEIPASS", app_dir())) / "localai" / "ui"
    return Path(__file__).resolve().parent / "ui"


def engine_dir() -> Path:
    """llama-server.exe + CUDA DLLs. Bundled next to the exe, else HOME/engine."""
    for cand in (app_dir() / "engine", HOME / "engine"):
        if (cand / "llama-server.exe").exists():
            return cand
    return HOME / "engine"


def src_dir() -> Path:
    """The on-disk source tree (for venv sidecars). Present on the dev machine."""
    if FROZEN:
        return HOME / "src" / "app"
    return Path(__file__).resolve().parent.parent


def voice_service_script() -> Path:
    return src_dir() / "localai" / "voice_service.py"


def whisper_dir() -> Path:
    return HOME / "voices" / "whisper"


def piper_voices_dir() -> Path:
    """Folder of Piper .onnx voices (bundled next to the exe, else HOME/voices)."""
    for cand in (app_dir() / "voices" / "piper" / "voices", HOME / "voices" / "piper" / "voices"):
        if cand.exists():
            return cand
    return HOME / "voices" / "piper" / "voices"


def ensure_dirs() -> None:
    for d in (DATA, LOGS, DEFAULT_MODELS_DIR):
        d.mkdir(parents=True, exist_ok=True)
