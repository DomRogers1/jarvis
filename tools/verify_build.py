"""Check that a built Jarvis contains every feature we've shipped.
usage: python tools/verify_build.py [C:\\LocalAI\\dist\\Jarvis]
Reads the compiled modules out of Jarvis.exe's archive (no need to run it) and the
UI files next to it, and checks each feature's key functions/markers are present."""
import marshal
import sys
from pathlib import Path

from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader

dist = Path(sys.argv[1] if len(sys.argv) > 1 else r"C:\LocalAI\dist\Jarvis")
ui = dist / "_internal" / "localai" / "ui"

car = CArchiveReader(str(dist / "Jarvis.exe"))
pyz_name = next(n for n in car.toc if n.endswith(".pyz") or n == "PYZ-00.pyz" or "PYZ" in n)
pyz = car.open_embedded_archive(pyz_name) if hasattr(car, "open_embedded_archive") else None
if pyz is None:
    raise SystemExit("could not open the PYZ archive")


def names(mod: str) -> set:
    """Every identifier and string constant in a compiled module (recursively)."""
    try:
        code = pyz.extract(mod)
    except Exception:
        return set()
    if isinstance(code, (bytes, bytearray)):
        code = marshal.loads(code)
    if isinstance(code, tuple):
        code = code[-1] if not hasattr(code[0], "co_names") else code[0]
    out, stack = set(), [code]
    while stack:
        c = stack.pop()
        out.update(c.co_names)
        out.update(c.co_varnames)
        out.add(c.co_name)
        for k in c.co_consts:
            if hasattr(k, "co_names"):
                stack.append(k)
            elif isinstance(k, str):
                out.add(k)
    return out


def has_text(rel: str, *needles) -> bool:
    try:
        t = (ui / rel).read_text("utf-8")
    except OSError:
        return False
    return all(n in t for n in needles)


V = lambda m, *syms: all(s in names(m) for s in syms)  # noqa: E731
checks = {
    "version 3.0 single-sourced":       V("localai", "3.0") and has_text("index.html", "settings-brand"),
    "1 voice input manager + tab":     V("localai.voice_input", "VoiceInput") and has_text("sections/voice_in.js"),
    "1 voice fix (sidecar, from source)": "PeekNamedPipe" in Path("C:/LocalAI/src/app/localai/voice_service.py").read_text("utf-8"),
    "16 settings tabs shipped":         len(list((ui / "sections").glob("*.js"))) >= 16
                                        and all(has_text("index.html", f"sections/{f.name}") for f in (ui / "sections").glob("*.js")),
    "2 voice output (Piper)":           V("localai.tts", "PiperTTS"),
    "3 PC agent + guardrails + kill":   V("localai.agent", "Tools", "_check_path", "_confirm", "parse_action", "explicit_tool")
                                        and V("localai.api", "agent_kill", "_agent_generate", "agent_confirm_result")
                                        and has_text("sections/agent.js") and has_text("index.html", "agent-confirm-overlay"),
    "3 agent can install + build":      V("localai.agent", "_run_proc", "_check_dir", "output_cb")
                                        and V("localai.api", "_agent_tools"),
    "4 self-update + rollback":         V("localai.selfupdate", "SelfUpdater", "backup", "restore", "rebuild", "bump_version"),
    "6 vision / screenshots":           V("localai.vision", "capture") and V("localai.api", "vision_send")
                                        and V("localai.server_manager", "--mmproj")
                                        and has_text("app.js", "handleImageFile", "captureAndAsk", "paste"),
    "7 tray + HUD + hotkeys":           V("localai.tray", "TrayManager", "apply_start_on_boot", "apply_hud")
                                        and (ui / "hud.html").exists() and V("localai.sysmon", "gpu"),
    "8 memory":                         V("localai.api", "_memory_system_prompt"),
    "9/11 folder watch + toasts":       V("localai.watcher", "FolderWatcher") and V("localai.notify", "notify"),
    "10 clipboard history":             V("localai.clipboard_watch", "ClipboardWatcher"),
    "12 file search (FTS5)":            V("localai.file_search", "FileIndex", "rebuild", "search") and any("bm25" in n for n in names("localai.file_search")),
    "13 app linking (Discord/Medal)":   V("localai.applinks", "DiscordRPC", "medal_present", "AppLinks"),
    "14 native task notifications":      V("localai.api", "_notify") and V("localai.notify", "notify")
                                        and V("localai.tray", "window_is_foreground", "tray.png")
                                        and has_text("sections/notifications.js"),
    "15 arc-reactor icon + favicon":    (ui / "tray.png").exists() and (ui / "icon.svg").exists()
                                        and has_text("index.html", "icon.svg"),
    "17 agent add-folder by path":      V("localai.api", "agent_add_folder")
                                        and has_text("sections/agent.js", "agent_add_folder"),
    "18 autonomous/overnight mode":     V("localai.api", "autonomous", "_keep_awake")
                                        and V("localai.settings_store", "autonomous_max_steps")
                                        and has_text("sections/agent.js", "Autonomous mode"),
    "19 robust action parser":          V("localai.agent", "_json_objects", "_loads_lenient", "has_action_marker")
                                        and V("localai.api", "parse_fail"),
    "20 goal pinned + progress trail":  V("localai.api", "goal_part", "_with_progress", "_progress_line"),
    "21 idle model auto-unload":        V("localai.api", "_idle_tick", "idle_unload_min")
                                        and V("localai.settings_store", "idle_unload_min")
                                        and has_text("sections/models.js", "idle_unload_min"),
    "22 vision mmproj guard + autodetect": V("localai.api", "_effective_mmproj", "_no_vision_reason")
                                        and V("localai.model_scan", "sibling_mmproj", "mmproj_detected")
                                        and has_text("sections/vision.js", "mmproj_detected"),
    "23 attach image then ask":          has_text("app.js", "pendingImage", "attachImage", "sendWithImage")
                                        and has_text("app.css", "attach-preview"),
    "24 offline lock covers shell":      V("localai.agent", "_NET_CMD_RE", "_run_proc", "is_blocked",
                                          "allowed_now", "http://127.0.0.1:1")
                                        and V("localai.netguard", "allowed_now"),
    "25 browser/credential data block":  V("localai.agent", "sensitive_hit",
                                          "_SENSITIVE_PATHS", "_SENSITIVE_NAMES"),
    "link reading (web)":               V("localai.web", "fetch", "extract_urls") and V("localai.netguard", "allow_outbound")
                                        and has_text("sections/web.js"),
    "26 link reader: browser UA + head meta": V("localai.web", "_head_summary", "_HEADERS", "_html_to_text"),
    "27 link reader: real-browser fallback": V("localai.web", "_browser_fetch", "_find_browser",
                                               "allow_browser", "--dump-dom"),
    "28 remote access: server + wiring":     V("localai.remote", "RemoteHub", "_Handler", "tailscale_ip",
                                               "events_since", "check_auth")
                                             and V("localai.api", "remote_status", "remote_set_enabled",
                                                   "remote_rotate_token", "_remote"),
    "29 remote access: phone UI tab":        has_text("sections/remote.js", "remote_status")
                                             and has_text("index.html", "sections/remote.js"),
    "30 remote access: QR code":             V("localai.qrgen", "make_svg", "generate", "_rs_ecc", "_format_bits")
                                             and V("localai.api", "remote_qr")
                                             and has_text("sections/remote.js", "remote_qr"),
    "31 remote access: keep PC awake":       V("localai.remote", "_KeepAwake", "_apply_keepawake", "set_keepawake")
                                             and V("localai.api", "remote_set_keepawake")
                                             and has_text("sections/remote.js", "remote_set_keepawake"),
    "32 remote access: test-connection":     V("localai.remote", "diagnose", "_firewall_rule_present") and V("localai.api", "remote_diagnose")
                                             and has_text("sections/remote.js", "remote_diagnose"),
    "33 remote access: phone PWA + alerts":  V("localai.remote", "_APP_ICON", "_ICON_SVG_SRC", "_PAGE_SRC"),
    "40 remote access: auto-rebind to Tailscale": V("localai.remote", "_bind", "_stop_server",
                                                     "_monitor_loop", "_start_monitor"),
    "41 chat mode switcher (Chat/Shannon/REA)": V("localai.api", "_forced_tool", "set_chat_mode")
                                               and V("localai.storage", "set_chat_mode", "_ensure_columns")
                                               and has_text("index.html", "mode-switch")
                                               and has_text("app.js", "chooseMode", "chatMode")
                                               and has_text("app.css", "mode-switch"),
    "42 custom personas (chat modes)": V("localai.api", "persona_save", "persona_delete",
                                         "_resolve_persona", "personas_list")
                                       and V("localai.settings_store", "personas")
                                       and has_text("sections/personas.js", "persona_save")
                                       and has_text("index.html", "sections/personas.js")
                                       and has_text("app.js", "renderModeSwitch", "persona:"),
    "43 pin a project folder to a chat": V("localai.api", "set_chat_folder", "_project_context")
                                         and V("localai.storage", "set_chat_folder")
                                         and V("localai.agent", "extra_roots")
                                         and has_text("index.html", "folder-chip", "folder-btn")
                                         and has_text("app.js", "pinFolder", "renderFolderChip")
                                         and has_text("app.css", "folder-chip"),
    "44 hands-free voice mode": V("localai.api", "voice_conversation")
                                and V("localai.settings_store", "continuous")
                                and has_text("index.html", "call-btn")
                                and has_text("app.js", "toggleHandsFree", "voice_conversation")
                                and has_text("app.css", "call-btn"),
    "45 chat with your files (RAG)": V("localai.api", "_rag_context", "rag_retrieve")
                                     and V("localai.file_search", "retrieve", "_best_window")
                                     and V("localai.settings_store", "answer_from_files")
                                     and has_text("sections/search.js", "answer_from_files"),
    "46 memory v2: typed + retrieval + learn": V("localai.storage", "retrieve_memory", "decay_memory",
                                                 "bump_memory", "memory_stats", "_mem_tokens", "_tier")
                                     and V("localai.api", "memory_learn", "_parse_memories",
                                           "memory_stats", "memory_decay", "_MEM_EXTRACT_SYS")
                                     and V("localai.settings_store", "max_inject")
                                     and has_text("sections/memory.js", "memory_learn", "memory_stats")
                                     and has_text("app.js", "currentChatId"),
    "47 skills (SKILL.md auto-load)": V("localai.skills", "SkillStore", "parse_skill_md",
                                        "retrieve", "import_path", "seed_if_empty", "slugify")
                                     and V("localai.api", "_skills_system_prompt", "skills_save",
                                           "skills_list", "skills_import", "_skills")
                                     and V("localai.settings_store", "max_inject")
                                     and has_text("sections/skills.js", "skills_save", "skills_preview")
                                     and has_text("index.html", "sections/skills.js"),
    "48 skill crystallization (learn from memory)": V("localai.crystallize", "cluster_memories",
                                        "parse_proposal", "coverage", "gate", "score", "run", "SKILL_SYNTH_SYS")
                                     and V("localai.api", "crystallize_scan", "crystallize_accept", "_llm_oneshot")
                                     and V("localai.settings_store", "crystallize_min")
                                     and has_text("sections/skills.js", "crystallize_scan", "crystallize_accept"),
    "49 drag-and-drop files to read (+zip)": has_text("app.js", "pendingFiles", "handleTextFile", "handleFile",
                                        "buildAttachedText", "userBubble", "unzip", "handleArchive", "decodeTextual")
                                     and has_text("index.html", "multiple", ".zip")
                                     and has_text("app.css", "attached-file", "file-chip"),
    "50 accent-colour theme + reactor welcome": has_text("app.js", "ACCENTS", "applyAccent", "welcomeNode",
                                        "fillWelcomeStatus", "QUICK_STARTS")
                                     and has_text("sections/appearance.js", "accent", "applyAccent")
                                     and has_text("index.html", "sections/appearance.js")
                                     and V("localai.settings_store", "DEFAULTS")
                                     and has_text("app.css", "reactor-welcome", "accent-sw", "welcome-card"),
    "34 JARVIS persona + boot greeting":     V("localai.assistant", "AssistantHub", "persona_prompt", "greeting")
                                             and V("localai.api", "_persona_prompt", "assistant_status")
                                             and has_text("sections/assistant.js", "persona_enabled")
                                             and has_text("index.html", "sections/assistant.js"),
    "35 reminders, timers & scheduled":      V("localai.assistant", "add_reminder", "add_reminder_from_sentence",
                                               "parse_when", "find_time", "_check_reminders", "_check_scheduled_briefing")
                                             and V("localai.api", "reminder_add", "_maybe_reminder_intent")
                                             and has_text("sections/assistant.js", "reminder_add"),
    "36 proactive briefing + health alerts": V("localai.assistant", "briefing", "_check_health")
                                             and V("localai.sysmon", "health") and V("localai.api", "briefing_now", "assistant_health"),
    "37 continuous conversation mode":       V("localai.voice_input", "listen") and V("localai.api", "_relisten_after_speech")
                                             and ("listen_now" in Path("C:/LocalAI/src/app/localai/voice_service.py").read_text("utf-8"))
                                             and has_text("sections/assistant.js", "continuous"),
    "38 autonomous work-until-done gate":    V("localai.api", "_AUTO_SYSTEM", "_AUTO_RECHECK", "_AUTO_NUDGE")
                                             and ("autonomous_max_minutes" in Path("C:/LocalAI/src/app/localai/settings_store.py").read_text("utf-8"))
                                             and has_text("sections/agent.js", "Max run time"),
    "39 autonomous verify-command gate":     V("localai.agent", "run_verify", "_run_proc", "_format_shell")
                                             and V("localai.api", "verify_command", "run_verify")
                                             and has_text("sections/agent.js", "verify_command"),
    "speed: prompt-cache-safe messages": V("localai.api", "_build_messages", "_turn_context", "_ctx_pool"),
    "speed: parallel link fetch":       V("localai.api", "ThreadPoolExecutor"),
    "speed: cached drive scan":         V("localai.model_scan", "_refresh_drives", "drive_info.json"),
    "speed: physical-core threads":     V("localai.server_manager", "physical_cores", "--threads", "cache_prompt"),
    "speed: adaptive stream redraw":    has_text("app.js", "lastLiveRender"),
    "bundled: pystray/keyboard/PIL/certifi": all(any(n == m or n.startswith(m + ".") for n in pyz.toc)
                                                 for m in ("pystray", "keyboard", "PIL", "certifi")),
    "engine present":                   (dist / "engine" / "llama-server.exe").exists(),
}
width = max(map(len, checks))
for k, ok in checks.items():
    print(f"  {'OK  ' if ok else 'MISSING'}  {k}")
bad = [k for k, ok in checks.items() if not ok]
print(f"\n{len(checks) - len(bad)}/{len(checks)} present" + (f" — missing: {bad}" if bad else ""))
sys.exit(1 if bad else 0)
