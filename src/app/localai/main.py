"""LocalAI entry point."""
import json
import logging
import os
import sys
import time

from . import __version__, netguard, paths
from .settings_store import Settings

log = logging.getLogger("localai")


def _setup_logging():
    paths.LOGS.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(paths.LOGS / "app.log", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    # No console in the packaged app: send stray prints/tracebacks to the log too.
    if sys.stdout is None or sys.stderr is None or getattr(sys, "frozen", False):
        stream = open(paths.LOGS / "app.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = stream
    sys.excepthook = lambda t, v, tb: log.error("Uncaught exception", exc_info=(t, v, tb))


def _selftest(window, api):
    """Checks that the window loaded the UI and the JS<->Python bridge works, then exits."""
    result = {"ok": False, "checks": {}}
    try:
        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                if window.evaluate_js("document.querySelectorAll('#model-picker option').length > 0"):
                    break
            except Exception:
                pass
            time.sleep(0.5)
        c = result["checks"]
        c["ui_loaded"] = bool(window.evaluate_js("document.querySelector('#model-picker') !== null"))
        c["bridge"] = bool(window.evaluate_js("typeof window.pywebview.api.get_state === 'function'"))
        c["vendor_libs"] = bool(window.evaluate_js("typeof marked === 'object' && typeof DOMPurify === 'function' && typeof hljs === 'object'"))
        c["settings_tabs"] = window.evaluate_js("SettingsRegistry.list().map(s => s.id)")
        c["picker_options"] = window.evaluate_js("document.querySelectorAll('#model-picker option').length")
        c["models_found"] = len(api.get_state()["models"])
        c["engine_found"] = (paths.engine_dir() / "llama-server.exe").exists()
        c["network_blocked"] = netguard.is_blocked()
        result["ok"] = all([c["ui_loaded"], c["bridge"], c["vendor_libs"], c["engine_found"]])

        # Optional end-to-end chat: --selftest-chat <model substring or "auto">
        if "--selftest-chat" in sys.argv:
            want = sys.argv[sys.argv.index("--selftest-chat") + 1].lower()
            models = api.get_state()["models"]
            choice = "auto" if want == "auto" else next(m["id"] for m in models if want in m["id"].lower())
            prompt = "Reply with one short friendly sentence."
            if "--selftest-prompt" in sys.argv:
                prompt = sys.argv[sys.argv.index("--selftest-prompt") + 1]
            chat = api.create_chat()
            # Drive it through the UI, like a user typing and pressing Enter.
            window.evaluate_js(f"document.querySelector('#model-picker').value = {json.dumps(choice)};")
            window.evaluate_js("(async () => { await LocalAI._openForTest(%s); "
                               "document.querySelector('#input').value = %s;"
                               "document.querySelector('#send-btn').click(); })()"
                               % (json.dumps(chat["id"]), json.dumps(prompt)))
            t0 = time.time()
            msgs = []
            while time.time() - t0 < 600:
                msgs = api.get_messages(chat["id"])
                if any(m["role"] == "assistant" for m in msgs) and not api._busy:
                    break
                time.sleep(1)
            time.sleep(1.5)
            asst = next((m for m in msgs if m["role"] == "assistant"), None)
            c["chat_reply"] = asst["content"][:200] if asst else None
            c["chat_meta"] = asst["meta"] if asst else None
            c["chat_rendered_in_ui"] = window.evaluate_js("document.querySelectorAll('.msg.assistant .md').length")
            c["chat_title"] = api._store.get_chat(chat["id"])["title"]
            api.delete_chat(chat["id"])
            api.unload_model()
            result["ok"] = result["ok"] and bool(asst and asst["content"].strip()) and c["chat_rendered_in_ui"] >= 1
    except Exception as e:
        result["error"] = repr(e)
    (paths.LOGS / "selftest.json").write_text(json.dumps(result, indent=2), "utf-8")
    window.destroy()


def main():
    paths.ensure_dirs()
    _setup_logging()
    log.info("Jarvis %s starting (frozen=%s)", __version__, getattr(sys, "frozen", False))
    settings = Settings()
    netguard.set_blocked(settings.get("network", "block_outbound", True))

    # Keep the embedded WebView2 from phoning home (updates, telemetry, SmartScreen).
    os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
        "--disable-background-networking --disable-component-update --disable-sync "
        "--disable-domain-reliability --no-pings --disable-features=msSmartScreenProtection")
    # Hugging Face libraries, if ever imported, must not reach the network.
    os.environ["HF_HUB_OFFLINE"] = "1"

    import webview

    from .api import Api
    from .server_manager import LlamaServer
    from .storage import Store

    store = Store()
    server = LlamaServer(settings.get("general", "server_port", 8765))
    api = Api(settings, store, server)
    from .clipboard_watch import ClipboardWatcher
    from .tts import PiperTTS
    clip = ClipboardWatcher(settings, store)
    clip.start()
    tts = PiperTTS(settings)
    api._tts = tts
    from .voice_input import VoiceInput
    voice = VoiceInput(settings)
    voice.set_api(api)
    api._voice = voice
    from .assistant import AssistantHub
    api._assistant = AssistantHub(api)
    from .watcher import FolderWatcher
    watch = FolderWatcher(settings, store, emit=api._emit)
    api._watcher = watch
    from .file_search import FileIndex
    api._index = FileIndex(settings)
    from .applinks import AppLinks
    applinks = AppLinks(settings, api)
    api._applinks = applinks
    from .selfupdate import SelfUpdater
    api._updater = SelfUpdater(settings, store, emit=api._emit)
    window = webview.create_window(f"Jarvis {__version__}", url=str(paths.ui_dir() / "index.html"), js_api=api,
                                   width=1320, height=860, min_size=(860, 560),
                                   background_color="#14141a", text_select=True)
    api._attach(window)

    # Optional always-on-top HUD widget (hidden until enabled in settings).
    hud_window = None
    if "--selftest" not in sys.argv:
        try:
            hud_window = webview.create_window(
                "Jarvis HUD", url=str(paths.ui_dir() / "hud.html"), js_api=api,
                width=260, height=150, frameless=True, on_top=True, resizable=False,
                hidden=True, background_color="#14141a")
            api._hud_window = hud_window
        except Exception:
            log.exception("could not create HUD window")

    from .tray import TrayManager
    tray = TrayManager(settings, api, window, hud_window)
    api._tray = tray

    def _on_closing():
        # Minimize-to-tray: hide instead of quitting when enabled.
        if "--selftest" not in sys.argv and tray.minimize_to_tray_enabled() \
                and settings.get("tray", "enabled", True):
            tray.hide_window()
            return False
        return True

    window.events.closing += _on_closing
    window.events.closed += lambda: (clip.stop(), tts.stop(), voice.stop(), watch.stop(),
                                      tray.stop(), applinks.stop(), api._remote.stop(),
                                      api._assistant.stop(), server.stop())
    # pywebview runs `func` in its own thread once the GUI loop is up. The HUD
    # webview window only exists after that point, so apply the HUD state here
    # rather than in tray.start() (which ran before the loop and threw).
    def _post_start():
        try:
            tray.apply_hud()
        except Exception:
            log.exception("apply_hud (post-start) failed")

    func, args = (_selftest, (window, api)) if "--selftest" in sys.argv else (_post_start, ())
    if "--selftest" not in sys.argv:
        voice.start()  # no-op unless Voice input is enabled in settings
        api._assistant.start()  # reminders, scheduled briefing, health alerts, boot greeting
        watch.start()  # polls only the folders you add, and only when enabled
        try:
            tray.start()
        except Exception:
            log.exception("tray failed to start")
        try:
            applinks.start()  # no-op unless app linking + Discord RPC are enabled
        except Exception:
            log.exception("app linking failed to start")
    def _enable_native_context_menus():
        """pywebview turns on WebView2's default context menu only in debug mode
        (edgechromium sets AreDefaultContextMenusEnabled = debug). Without it the
        spell-check squiggles show but right-click offers no corrections. Re-enable
        just the context menu — devtools/status bar stay off — so typos are fixable."""
        try:
            from webview.platforms import edgechromium as _ec
        except Exception:
            return
        orig = _ec.EdgeChrome.on_webview_ready
        if getattr(orig, "_jarvis_ctxmenu", False):
            return

        def patched(self, sender, args):
            orig(self, sender, args)
            try:
                sender.CoreWebView2.Settings.AreDefaultContextMenusEnabled = True
            except Exception:
                log.exception("enable context menus failed")

        patched._jarvis_ctxmenu = True
        _ec.EdgeChrome.on_webview_ready = patched

    _enable_native_context_menus()
    try:
        webview.start(func, args, gui="edgechromium", http_server=True, private_mode=True,
                      debug="--debug" in sys.argv)
    except Exception:
        log.exception("webview failed")
        raise
    finally:
        clip.stop()
        tts.stop()
        voice.stop()
        try:
            api._assistant.stop()
        except Exception:
            pass
        watch.stop()
        try:
            tray.stop()
        except Exception:
            pass
        try:
            applinks.stop()
        except Exception:
            pass
        server.stop()
        log.info("Jarvis stopped")


if __name__ == "__main__":
    main()
