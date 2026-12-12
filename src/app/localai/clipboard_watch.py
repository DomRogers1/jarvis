"""Background clipboard-history capture (Windows, ctypes only — no extra deps).

Polls the clipboard ~once a second and records changed text via the Store.
Reads its settings each loop, so toggling the feature or changing the history
length takes effect live without a restart.
"""
import ctypes
import logging
import threading

log = logging.getLogger("localai")

CF_UNICODETEXT = 13
_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32
_kernel32.GlobalLock.restype = ctypes.c_void_p
_kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
_kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
_user32.GetClipboardData.restype = ctypes.c_void_p


def read_clipboard_text():
    """The clipboard's unicode text, or None if there isn't any / it's busy."""
    if not _user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return None
    if not _user32.OpenClipboard(0):
        return None
    try:
        h = _user32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return None
        ptr = _kernel32.GlobalLock(h)
        if not ptr:
            return None
        try:
            return ctypes.c_wchar_p(ptr).value
        finally:
            _kernel32.GlobalUnlock(h)
    finally:
        _user32.CloseClipboard()


class ClipboardWatcher:
    def __init__(self, settings, store):
        self._settings = settings
        self._store = store
        self._stop = threading.Event()
        self._thread = None
        self._last = None

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="clipboard", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.wait(1.0):
            try:
                cfg = self._settings.get("clipboard") or {}
                if not cfg.get("enabled", True):
                    continue
                text = read_clipboard_text()
                if text is None or text == self._last:
                    continue
                self._last = text
                self._store.add_clip(text, cfg.get("max_items", 200))
            except Exception:
                log.debug("clipboard poll failed", exc_info=True)
