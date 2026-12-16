"""JSON settings, namespaced by section so new settings tabs can add keys freely.

settings.json layout:
{
  "general":  {...},
  "models":   {"scan_folders": [...], "profiles": {model_id: {...}}, "last_model": ...},
  "network":  {...},
  "router":   {...},
  "<any new section>": {...}
}
Unknown sections/keys are preserved, so newer UI sections never lose data.
"""
import copy
import json
import os
import threading
from pathlib import Path

from . import paths

# Built-in "Coder" persona shipped with the app: pins the Qwen4 MoE model, uses a low
# temperature for reliable code, and a coding-focused system prompt. Only runtime behaviour
# (model choice, temperature, system prompt) — never touches model weights/abliteration.
_BUILTIN_CODER = {
    "id": "coder",
    "name": "Coder",
    "system": (
        "You are an expert software engineer. Produce correct, idiomatic, production-quality code.\n"
        "- Briefly state key assumptions, then give complete, runnable code — no placeholders or omitted logic unless asked.\n"
        "- Follow the conventions of the language and any existing code; keep solutions clear and minimal.\n"
        "- Handle edge cases, errors and obvious security issues.\n"
        "- Explain non-obvious decisions concisely; keep prose tight.\n"
        "- If the request is ambiguous, make a sensible choice and note it rather than stalling."
    ),
    "model": "Qwen4-35B-A3B-abliterated-Mix-31G",
    "temperature": 0.2,
}

DEFAULTS = {
    "general": {"server_port": 8765, "theme": "dark", "idle_unload_min": 10},
    "appearance": {"accent": "purple"},   # accent colour key (see ACCENTS in app.js)
    "models": {
        "scan_folders": [str(paths.DEFAULT_MODELS_DIR)],
        "profiles": {},
        "last_model": None,
    },
    "network": {"block_outbound": True},
    "router": {"enabled": True},
    "memory": {"enabled": True, "retrieve": True, "max_inject": 8, "cold_days": 30},
    "skills": {"enabled": True, "max_inject": 3, "crystallize_min": 4, "crystallize_min_coverage": 0.5},
    "remote": {"enabled": False, "bind": "tailscale", "port": 8765, "keep_awake": True},
    "assistant": {
        "persona_enabled": True, "name": "Jarvis", "address": "", "persona_text": "",
        "greet_on_start": True, "briefing_time": "",
        "reminders": [], "health_alerts": False, "health_speak": True,
        "health": {"gpu_temp_c": 85, "vram_pct": 96, "ram_pct": 92, "disk_free_gb": 10},
    },
    # Chat personas shown in the mode switcher. Ships with a built-in "Coder"; users can
    # add their own. Each item: {id, name, system, model ("" = auto/route), temperature}.
    "personas": {"items": [_BUILTIN_CODER]},
    "clipboard": {"enabled": True, "max_items": 200},
    "voice_out": {"enabled": False, "voice": None, "speed": 1.0, "final_only": True},
    "voice_in": {"enabled": False, "wake_enabled": True, "wake_word": "hey_jarvis",
                 "whisper_model": "base", "device_index": None, "ptt_hotkey": "f8",
                 "barge_in": True,
                 # Hands-free: after a spoken reply, reopen the mic for a follow-up with no
                 # wake word, so talk/listen loops like a call. Driven by the call button.
                 "continuous": False},
    "agent": {
        "enabled": False,
        # Safe default: only the user's Documents folder. Full disk is never allowed;
        # the user adds folders here. File tools are confined to these roots.
        "allowed_folders": [str(Path.home() / "Documents")],
        # Per-action-type confirmation. True = ask the user before doing it.
        "confirm": {
            "read_file": False, "list_dir": False, "fetch_web": False,
            "write_file": True, "delete": True, "run_shell": True, "open_app": True,
        },
        # A build task (write files, install deps, compile, read errors, fix, retry)
        # needs many steps and long-running commands.
        "max_steps": 20,
        "shell_timeout_sec": 600,
        # Autonomous ("overnight") mode. When on, the agent approves its own
        # actions and keeps working without stopping — so a long build can run
        # unattended — until it finishes, hits the safety cap below, or the kill
        # switch is used. It stays confined to allowed_folders and stays offline
        # (netguard keeps blocking outbound). Default OFF.
        "autonomous": False,
        "autonomous_max_steps": 1000,  # hard backstop so it can't spin forever (no-progress guard + kill switch catch runaways sooner)
        # Wall-clock budget for one unattended "work until done" run. Time is the
        # real leash for a multi-hour session; the step count is only a backstop.
        # It pauses (not fails) at whichever cap it hits first, so "keep going"
        # can resume. 0 = no time cap (steps + kill switch only).
        "autonomous_max_minutes": 180,
        # Optional objective done-gate for autonomous runs: a shell command that must
        # exit 0 before the task counts as complete (e.g. "npm test", "cargo build").
        # Blank = fall back to the model's self-review. Runs behind the agent guardrails.
        "verify_command": "",
        "verify_timeout_sec": 900,
    },
    "watch": {
        "enabled": False,
        "folders": [],          # folders to watch for changes
        "notify": True,         # pop a Windows notification when something changes
        "interval_sec": 60,     # how often to rescan
        "ignore_hidden": True,
    },
    "search": {
        "folders": [],          # folders to index for natural-language file search
        "max_file_kb": 512,     # skip text files larger than this
        # When on, normal chat retrieves relevant passages from the indexed files and
        # feeds them to the model so it can answer from your documents ("chat with files").
        "answer_from_files": False,
    },
    "vision": {
        "enabled": False,
        "model_id": None,       # which model answers about screenshots (needs an mmproj)
        "hotkey": "ctrl+alt+s",
        "capture_mode": "full",  # "full" screen or "window" (active window)
    },
    "tray": {
        "enabled": True,            # show a system-tray icon
        "minimize_to_tray": False,  # closing the window hides it to the tray instead of quitting
        "hud": False,               # show the always-on-top HUD widget
        "hud_position": "bottom-right",
        "hotkey": "ctrl+alt+j",     # global hotkey to bring up the chat window
        "start_on_boot": False,
    },
    "notifications": {
        "enabled": False,             # native Windows notifications for task events
        "only_when_unfocused": True,  # don't toast while the Jarvis window is in front
        "done": True,                 # a reply or agent task finished
        "input": True,                # the agent is waiting for your approval
        "error": True,                # a reply or task hit an error
    },
    "apps": {
        "enabled": False,           # external app linking, off by default
        "discord_rpc": False,       # Discord Rich Presence (local, via the Discord client)
        "discord_client_id": "",    # free Discord application id (no bot needed)
        "custom": [],               # [{name, path}] user-added local apps
    },
    "selfupdate": {
        "enabled": False,           # Jarvis only edits/rebuilds itself when explicitly asked
    },
    "web": {
        "read_links": False,        # read URLs you paste into chat (opt-in; makes outbound requests)
        "max_pages": 3,             # at most this many links fetched per message
        "max_chars": 6000,          # characters kept from each page
        "https_only": False,        # refuse plain http:// links
    },
}

# Defaults for a model's profile. Launch keys feed llama-server; sampling keys
# go in each request. "auto" lets llama.cpp's --fit choose GPU/CPU placement.
PROFILE_DEFAULTS = {
    "display_name": "",
    "tags": ["general"],
    "temperature": 0.7,
    "top_p": 0.95,
    "ctx": 16384,
    "system_prompt": "",
    "n_gpu_layers": "auto",
    "n_cpu_moe": "auto",
    # q8_0 halves the KV-cache memory (RAM for CPU-resident layers, VRAM otherwise) vs
    # f16, with negligible quality loss and well-supported under flash-attn. Known models
    # set this explicitly in their preset; this default governs any un-profiled model.
    "kv_cache_type": "q8_0",
    "fit_margin_mib": 256,
    "threads": "auto",   # auto = physical cores (benchmarked fastest)
    "ubatch": "auto",    # llama.cpp physical batch; auto = its default (512)
    "extra_args": "",
    "tok_s": None,
    "mmproj": "",  # path to a multimodal projector .gguf; set => this model can see images
}

# Presets matched against the GGUF filename (case-insensitive substring).
PRESETS = [
    # Per the model card: keep the 11.5 GB n-gram table on disk (read on demand from
    # the SSD), and use the built-in MTP head for speculative decoding.
    # Placement is set by hand: the -ot flag below makes llama.cpp's --fit give up, and
    # then the whole model lands on the GPU and spills into shared RAM (14.7 tok/s).
    # n_cpu_moe = MoE layers whose experts live in RAM (higher = less VRAM used).
    # Fresh 32K sweep (2026-12-13, best-of-2 at the real profile, MTP on):
    #   15=51.3  14=57.7  13=56.0  12=49.2 tok/s; 11 spills to ~20.
    # Picked 14: fastest (+12.5% vs 15) and still ~0.9 GB VRAM spare -- the most
    # experts on GPU while staying clear of the spill cliff (which hits at 11).
    # Threads = physical cores (the default): 8 vs llama.cpp's 16 measured prompt reading
    # 340 -> 731 tok/s and generation 41 -> 48 tok/s on a 5K-token prompt (2026-12-06).
    # Context raised 32K -> 64K (2026-12-16): the KV cache went q8_0 -> q4_0, which halves
    # per-token KV, so 64K at q4_0 costs ~the same VRAM as 32K at q8_0 -- the n_cpu_moe=14
    # tuning and spill margin below still hold, and it matches the proven load-qwen4 64K config.
    ("qwen4-35b-a3b", {"display_name": "Qwen4 35B-A3B", "tags": ["coding", "general"],
                       "temperature": 1.0, "top_p": 0.95, "ctx": 65536,
                       "kv_cache_type": "q4_0", "n_gpu_layers": 999, "n_cpu_moe": 14,
                       "extra_args": "--load-mode mmap --lazy-mode on -ot per_layer_token_embd=CPU "
                                     "--top-k 20 --min-p 0.0 --spec-type draft-mtp --spec-draft-n-max 2"}),
    # Qwen3-Coder-Next 80B-A3B (qwen3next arch, 48 layers, 512 experts/10 active, ~3B active).
    # Coder/instruct model -- NOT a thinking model (its template only allows optional
    # natural-language reasoning before a call), so no --reasoning toggle is needed; it
    # emits Qwen3-Coder XML tool-calls that llama.cpp parses cleanly via --jinja (verified).
    # 38 GB at Q3_K_XL does not fit 16 GB VRAM, so most experts live in system RAM.
    # n_cpu_moe sweep at 32K ctx (2026-12-13): auto-fit spilled (VRAM 15.8G, 1.3 tok/s).
    # Explicit ngl=999 + n_cpu_moe: 48=3985MiB/15.2  40=10189/16.6  36=13027/~18  32=15773/19.9
    #   24=15825/9.7 (spill cliff). VRAM is stable vs prompt size (compute buffer fixed).
    # Picked 36: ~18 tok/s gen with 3.3 GB VRAM headroom -- safe for long unattended scans
    # even while the GPU is used elsewhere; 32 is a touch faster but leaves only ~0.5 GB.
    # Abliteration is in the weights, untouched here. See [[abliteration-preserve]] / tools/shannon.
    ("qwen3-coder-next", {"display_name": "Qwen3-Coder-Next 80B", "tags": ["coding", "general"],
                          "temperature": 0.7, "top_p": 0.8, "ctx": 32768,
                          "kv_cache_type": "q8_0", "n_gpu_layers": 999, "n_cpu_moe": 36}),
    ("devstral", {"display_name": "Devstral Small 2 24B", "tags": ["coding"],
                  # 12K is the largest context that keeps the whole model in 16 GB VRAM
                  # (Windows uses ~1 GB): 27 tok/s vs 17 tok/s at 16K. Keep the default
                  # ubatch: 1024 overflows VRAM and cut prompt reading 1,200 -> 390 tok/s.
                  "temperature": 0.15, "top_p": 0.95, "ctx": 12288,
                  "kv_cache_type": "q8_0"}),
    # ubatch 1024: prompt reading 3,370 -> 3,900 tok/s, same generation speed (2026-12-06)
    ("gpt-oss-20b", {"display_name": "gpt-oss 20B v2", "tags": ["general"],
                     # Pinned to f16 KV: this model was benchmarked at f16 and fits VRAM
                     # whole, so keep its measured behaviour rather than inherit the default.
                     "temperature": 1.0, "top_p": 1.0, "ctx": 32768, "ubatch": 1024,
                     "kv_cache_type": "f16"}),
    # Part of Gemma sits in system RAM. ubatch 1024 lets llama.cpp run those layers' prompt
    # work on the GPU: prompt reading 59 -> 375-570 tok/s, generation 5.5 -> 7 tok/s (2026-12-06).
    ("gemma-4-31b", {"display_name": "Gemma 4 31B", "tags": ["general"],
                     "temperature": 1.0, "top_p": 0.95, "ctx": 8192,
                     "kv_cache_type": "q8_0", "ubatch": 1024}),
]


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


class Settings:
    def __init__(self, path: Path | None = None):
        self.path = path or (paths.DATA / "settings.json")
        self._lock = threading.RLock()
        self._data = copy.deepcopy(DEFAULTS)
        if self.path.exists():
            try:
                self._data = _deep_merge(DEFAULTS, json.loads(self.path.read_text("utf-8")))
            except (OSError, ValueError):
                # Keep the broken file for inspection; start from defaults.
                self.path.replace(self.path.with_suffix(".json.bad"))
        self._save()

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self._data, indent=2), "utf-8")
        os.replace(tmp, self.path)

    def all(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._data)

    def get(self, section: str, key: str | None = None, default=None):
        with self._lock:
            sec = self._data.get(section, {})
            if key is None:
                return copy.deepcopy(sec)
            return copy.deepcopy(sec.get(key, default))

    def update(self, section: str, values: dict) -> dict:
        with self._lock:
            self._data[section] = _deep_merge(self._data.get(section, {}), values)
            self._save()
            return copy.deepcopy(self._data[section])

    # --- model profiles -------------------------------------------------
    def profile(self, model_id: str, filename: str = "") -> dict:
        with self._lock:
            prof = copy.deepcopy(PROFILE_DEFAULTS)
            key = (filename or model_id).lower()
            for needle, preset in PRESETS:
                if needle in key:
                    prof.update(copy.deepcopy(preset))
                    break
            if not prof["display_name"]:
                prof["display_name"] = model_id
            stored = self._data["models"]["profiles"].get(model_id, {})
            prof.update(copy.deepcopy(stored))
            return prof

    def update_profile(self, model_id: str, values: dict) -> None:
        allowed = set(PROFILE_DEFAULTS)
        clean = {k: v for k, v in values.items() if k in allowed}
        with self._lock:
            profs = self._data["models"]["profiles"]
            profs[model_id] = {**profs.get(model_id, {}), **clean}
            self._save()
