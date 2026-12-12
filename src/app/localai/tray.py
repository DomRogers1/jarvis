"""System tray icon, always-on-top HUD and global hotkey (Module 7).

Runs in the main process. The tray icon (pystray) gives Show / quick-toggles /
Quit; a global hotkey (keyboard) brings the chat window to the front; the HUD is
a small frameless always-on-top pywebview window near the tray. Everything is
guarded so a failure here can never bring the app down.
"""
import ctypes
import logging
import os
import subprocess
import sys
import threading

from . import __version__, paths

log = logging.getLogger("localai.tray")

_SW_RESTORE = 9
_user32 = ctypes.windll.user32 if sys.platform == "win32" else None


class TrayManager:
    def __init__(self, settings, api, window, hud_window=None):
        self._settings = settings
        self._api = api
        self._window = window
        self._hud = hud_window
        self._icon = None
        self._hotkey_handle = None
        self._hotkey_registered = None
        self._vision_handle = None
        self._vision_registered = None
        self._win_title = f"Jarvis {__version__}"
        self._hud_visible = False

    def _cfg(self):
        return self._settings.get("tray") or {}

    # -- lifecycle --------------------------------------------------------
    def start(self):
        cfg = self._cfg()
        if cfg.get("enabled", True):
            self._start_icon()
        self._apply_hotkey(cfg.get("hotkey"))
        self._apply_vision_hotkey()
        # apply_hud() is deferred to after the GUI loop starts (see main.py's
        # _post_start); calling it here raised "Main window failed to start"
        # because the HUD webview window isn't running yet at tray.start() time.
        self.apply_start_on_boot(cfg.get("start_on_boot", False))

    def _apply_vision_hotkey(self):
        """Register the screenshot→vision hotkey when the vision feature is on."""
        if self._vision_handle is not None:
            try:
                import keyboard
                keyboard.remove_hotkey(self._vision_handle)
            except Exception:
                pass
            self._vision_handle = None
            self._vision_registered = None
        vcfg = self._settings.get("vision") or {}
        hk = (vcfg.get("hotkey") or "").strip()
        if not vcfg.get("enabled") or not hk:
            return
        try:
            import keyboard
            self._vision_handle = keyboard.add_hotkey(hk, self._api.vision_hotkey)
            self._vision_registered = hk
        except Exception:
            log.exception("vision hotkey registration failed")
            self._vision_handle = None

    def stop(self):
        self._remove_hotkey()
        if self._vision_handle is not None:
            try:
                import keyboard
                keyboard.remove_hotkey(self._vision_handle)
            except Exception:
                pass
            self._vision_handle = None
        if self._icon:
            try:
                self._icon.stop()
            except Exception:
                pass
            self._icon = None

    # -- window control ---------------------------------------------------
    def show_window(self):
        try:
            self._window.show()
        except Exception:
            pass
        if _user32:
            try:
                hwnd = _user32.FindWindowW(None, self._win_title)
                if hwnd:
                    _user32.ShowWindow(hwnd, _SW_RESTORE)
                    _user32.SetForegroundWindow(hwnd)
            except Exception:
                pass

    def hide_window(self):
        try:
            self._window.hide()
        except Exception:
            pass

    def minimize_to_tray_enabled(self) -> bool:
        return bool(self._cfg().get("minimize_to_tray", False))

    # -- tray icon --------------------------------------------------------
    def _make_image(self):
        from PIL import Image
        try:
            return Image.open(paths.ui_dir() / "tray.png").convert("RGBA")
        except Exception:
            log.exception("tray png missing; drawing fallback")
            from PIL import ImageDraw
            img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
            ImageDraw.Draw(img).ellipse((4, 4, 60, 60), fill=(34, 211, 238, 255))
            return img

    # -- notifications ----------------------------------------------------
    def window_is_foreground(self) -> bool:
        """True when the chat window is the active window (so a toast is redundant)."""
        if not _user32:
            return True
        try:
            hwnd = _user32.FindWindowW(None, self._win_title)
            return bool(hwnd) and _user32.GetForegroundWindow() == hwnd
        except Exception:
            return True

    def notify_balloon(self, title: str, message: str) -> bool:
        """Tray-icon balloon fallback, if the WinRT toast path is unavailable."""
        try:
            if self._icon:
                self._icon.notify(str(message)[:250], str(title))
                return True
        except Exception:
            log.exception("tray balloon failed")
        return False

    def _start_icon(self):
        try:
            import pystray
            from pystray import MenuItem as Item

            def quick(which):
                return lambda icon, item: self._api.toggle_quick(which)

            menu = pystray.Menu(
                Item("Show Jarvis", lambda icon, item: self.show_window(), default=True),
                pystray.Menu.SEPARATOR,
                Item("Voice input",
                     quick("mic"), checked=lambda i: self._settings.get("voice_in", "enabled", False)),
                Item("Voice output",
                     quick("voice"), checked=lambda i: self._settings.get("voice_out", "enabled", False)),
                Item("PC Agent",
                     quick("agent"), checked=lambda i: self._settings.get("agent", "enabled", False)),
                pystray.Menu.SEPARATOR,
                Item("Quit Jarvis", lambda icon, item: self._quit()),
            )
            self._icon = pystray.Icon("Jarvis", self._make_image(), "Jarvis", menu)
            self._icon.run_detached()
        except Exception:
            log.exception("tray icon failed to start")
            self._icon = None

    def _quit(self):
        try:
            self._icon and self._icon.stop()
        except Exception:
            pass
        try:
            self._window.destroy()
        except Exception:
            pass

    # -- global hotkey ----------------------------------------------------
    def _apply_hotkey(self, hotkey):
        self._remove_hotkey()
        hotkey = (hotkey or "").strip()
        if not hotkey:
            return
        try:
            import keyboard
            self._hotkey_handle = keyboard.add_hotkey(hotkey, self.show_window)
            self._hotkey_registered = hotkey
        except Exception:
            log.exception("global hotkey registration failed")
            self._hotkey_handle = None

    def _remove_hotkey(self):
        if self._hotkey_handle is not None:
            try:
                import keyboard
                keyboard.remove_hotkey(self._hotkey_handle)
            except Exception:
                pass
            self._hotkey_handle = None
            self._hotkey_registered = None

    # -- HUD --------------------------------------------------------------
    def apply_hud(self):
        if not self._hud:
            return
        cfg = self._cfg()
        want = bool(cfg.get("hud"))
        try:
            if want:
                self._position_hud(cfg.get("hud_position", "bottom-right"))
                self._hud.show()
            else:
                self._hud.hide()
            self._hud_visible = want
        except Exception:
            log.exception("HUD show/hide failed")

    def hud_visible(self) -> bool:
        return self._hud_visible

    def _position_hud(self, where):
        if not _user32:
            return
        try:
            sw = _user32.GetSystemMetrics(0)
            sh = _user32.GetSystemMetrics(1)
            w, h = 260, 150
            margin = 16
            taskbar = 56
            pos = {
                "bottom-right": (sw - w - margin, sh - h - taskbar),
                "bottom-left": (margin, sh - h - taskbar),
                "top-right": (sw - w - margin, margin),
                "top-left": (margin, margin),
            }.get(where, (sw - w - margin, sh - h - taskbar))
            self._hud.move(*pos)
        except Exception:
            pass

    # -- reconfigure on settings change -----------------------------------
    def reconfigure(self):
        cfg = self._cfg()
        # tray icon on/off
        if cfg.get("enabled", True) and not self._icon:
            self._start_icon()
        elif not cfg.get("enabled", True) and self._icon:
            try:
                self._icon.stop()
            except Exception:
                pass
            self._icon = None
        # hotkey
        if (cfg.get("hotkey") or "").strip() != (self._hotkey_registered or ""):
            self._apply_hotkey(cfg.get("hotkey"))
        self._apply_vision_hotkey()
        self.apply_hud()
        self.apply_start_on_boot(cfg.get("start_on_boot", False))

    # -- start on boot ----------------------------------------------------
    def _startup_lnk(self):
        appdata = os.environ.get("APPDATA", "")
        return os.path.join(appdata, "Microsoft", "Windows", "Start Menu",
                            "Programs", "Startup", "Jarvis.lnk")

    def apply_start_on_boot(self, enable: bool):
        lnk = self._startup_lnk()
        try:
            if enable:
                target = sys.executable if paths.FROZEN else str(paths.VENV_PY)
                args = "" if paths.FROZEN else "-m localai.main"
                workdir = str(paths.app_dir())
                ps = (
                    "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
                    "$s.TargetPath='{target}';$s.Arguments='{args}';"
                    "$s.WorkingDirectory='{wd}';$s.Save()"
                ).format(lnk=lnk, target=target, args=args, wd=workdir)
                subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                               capture_output=True, text=True, timeout=15,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            elif os.path.exists(lnk):
                os.remove(lnk)
        except Exception:
            log.exception("start-on-boot update failed")
