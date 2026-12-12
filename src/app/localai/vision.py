"""Screen capture for the vision feature (Module 6).

Grabs the full screen or the active window with Pillow's ImageGrab (Windows),
returns a PNG data URI ready to drop into a multimodal chat message. The image is
sent only to the local model — never off the machine.
"""
import base64
import ctypes
import io


def _to_data_uri(img) -> dict:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    raw = buf.getvalue()
    b64 = base64.b64encode(raw).decode("ascii")
    return {"data_url": f"data:image/png;base64,{b64}", "width": img.width, "height": img.height,
            "bytes": len(raw)}


def _active_window_bbox():
    u = ctypes.windll.user32
    hwnd = u.GetForegroundWindow()
    rect = ctypes.wintypes.RECT()
    if hwnd and u.GetWindowRect(hwnd, ctypes.byref(rect)):
        if rect.right > rect.left and rect.bottom > rect.top:
            return (rect.left, rect.top, rect.right, rect.bottom)
    return None


def capture(mode: str = "full") -> dict:
    """mode: 'full' (all screens) or 'window' (active window). Returns a data-URI dict."""
    import ctypes.wintypes  # noqa: F401 - populate ctypes.wintypes.RECT
    from PIL import ImageGrab
    bbox = None
    if mode == "window":
        bbox = _active_window_bbox()
    img = ImageGrab.grab(bbox=bbox, all_screens=(bbox is None))
    return _to_data_uri(img)
