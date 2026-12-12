"""JARVIS-style ambient features, all offline and built on parts that already exist:

  * a persona woven into the chat system prompt (name + how it addresses you),
  * a spoken boot greeting with a quick status line,
  * reminders / timers / a scheduled daily briefing (one background thread),
  * a proactive status briefing (system health + folder changes + reminders),
  * spoken, debounced system-health alerts (GPU temp, VRAM, RAM, disk).

It speaks through the existing PiperTTS (CPU, never the GPU) and toasts through
notify.py, so nothing new leaves the machine and nothing competes with the model.
Reminders live in settings ("assistant.reminders"), so they survive restarts with
no new database table.
"""
import re
import threading
import time
import uuid
from datetime import datetime, timedelta

from . import notify, sysmon

_DEFAULT_PERSONA = (
    "You are {name}, a calm, precise, lightly witty personal AI assistant in the spirit "
    "of a trusted butler. Keep replies concise and a touch dry — a little understated "
    "humour is welcome, but answer the question first. You run entirely offline on the "
    "user's own PC: no cloud, nothing leaves the machine.")

_NAMED_HOURS = {"morning": 8, "afternoon": 14, "evening": 18, "night": 21}


# --- natural-language time parsing --------------------------------------------
def _clock_from(h, m, ap):
    hh, mm = int(h), int(m or 0)
    if ap == "pm" and hh < 12:
        hh += 12
    if ap == "am" and hh == 12:
        hh = 0
    return max(0, min(23, hh)), max(0, min(59, mm))


def _next_at(now: datetime, hh: int, mm: int) -> float:
    cand = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if cand <= now:
        cand += timedelta(days=1)
    return cand.timestamp()


def find_time(text: str, now: datetime):
    """Return (due_epoch, repeat, (start,end)) for the first time phrase in text, or
    (None, 'none', None). repeat is one of none|daily|weekdays|weekly."""
    t = (text or "").lower()

    m = re.search(r"every\s+(day|morning|afternoon|evening|night|weekday|weekdays|week)"
                  r"(?:\s+at\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?)?", t)
    if m:
        unit = m.group(1)
        repeat = "weekly" if unit == "week" else ("weekdays" if unit.startswith("weekday") else "daily")
        if m.group(2):
            hh, mm = _clock_from(m.group(2), m.group(3), m.group(4))
        else:
            hh, mm = _NAMED_HOURS.get(unit, 8), 0
        due = _next_at(now, hh, mm)
        if repeat == "weekdays":
            while datetime.fromtimestamp(due).weekday() >= 5:
                due += 86400
        return due, repeat, m.span()

    m = re.search(r"\b(?:(?:in|for)\s+)?(\d+(?:\.\d+)?)\s*"
                  r"(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?)\b", t)
    if m:
        n, u = float(m.group(1)), m.group(2)
        mult = (1 if u.startswith("sec") else 60 if u.startswith("min")
                else 3600 if u.startswith(("hour", "hr")) else 86400)
        return now.timestamp() + n * mult, "none", m.span()

    m = re.search(r"\btomorrow\b(?:\s+at\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?)?", t)
    if m:
        hh, mm = _clock_from(m.group(1), m.group(2), m.group(3)) if m.group(1) else (9, 0)
        base = now + timedelta(days=1)
        return base.replace(hour=hh, minute=mm, second=0, microsecond=0).timestamp(), "none", m.span()

    m = re.search(r"\bat\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", t)
    if not m:
        m = re.search(r"\b(\d{1,2}):(\d{2})\s*(am|pm)?\b", t)
    if m:
        hh, mm = _clock_from(m.group(1), m.group(2), m.group(3))
        return _next_at(now, hh, mm), "none", m.span()

    return None, "none", None


def parse_when(text: str, now: datetime):
    due, repeat, _ = find_time(text, now)
    return due, repeat


class AssistantHub:
    """Persona + greeting + a single daemon thread driving reminders, the scheduled
    briefing, and health alerts. One per Api."""

    def __init__(self, api):
        self._api = api
        self._stop = threading.Event()
        self._thread = None
        self._alert_cooldown: dict = {}
        self._last_briefing = 0.0
        self._rlock = threading.Lock()   # guards reminders read-modify-write

    # --- lifecycle ----------------------------------------------------
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="assistant", daemon=True)
        self._thread.start()
        if self._s("greet_on_start", True):
            threading.Thread(target=self._greet_delayed, name="assistant-greet", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.wait(15):
            try:
                self._tick()
            except Exception:
                pass

    def _tick(self):
        now = time.time()
        self._check_reminders(now)
        self._check_scheduled_briefing(now)
        self._check_health(now)

    # --- settings helpers ---------------------------------------------
    def _s(self, key, default=None):
        return self._api._settings.get("assistant", key, default)

    def _name(self) -> str:
        return (self._s("name", "Jarvis") or "Jarvis").strip() or "Jarvis"

    def _address(self) -> str:
        return (self._s("address", "") or "").strip()

    def _voice_on(self) -> bool:
        return bool(self._api._tts and self._api._settings.get("voice_out", "enabled", False))

    def _speak(self, text: str):
        if text and self._voice_on():
            try:
                self._api._tts.speak(text)
            except Exception:
                pass

    # --- persona + greeting -------------------------------------------
    def persona_prompt(self) -> str:
        if not self._s("persona_enabled", True):
            return ""
        custom = (self._s("persona_text", "") or "").strip()
        if custom:
            return custom
        base = _DEFAULT_PERSONA.format(name=self._name())
        addr = self._address()
        if addr:
            base += f' When it feels natural (not in every line), you may address the user as "{addr}".'
        return base

    def greeting(self) -> str:
        h = datetime.now().hour
        part = "Good morning" if h < 12 else "Good afternoon" if h < 18 else "Good evening"
        addr = self._address()
        hello = f"{part}, {addr}." if addr else part + "."
        try:
            n = len(self._api._models())
        except Exception:
            n = 0
        bits = [f"{n} model{'' if n == 1 else 's'} ready"]
        try:
            g = sysmon.gpu()
            if g.get("gpu_name"):
                util = g.get("gpu_util") or 0
                bits.append("GPU idle" if util < 15 else f"GPU at {util}%")
        except Exception:
            pass
        return f"{hello} {self._name()} online. " + ", ".join(bits) + "."

    def _greet_delayed(self):
        time.sleep(2.0)
        self._speak(self.greeting())

    # --- reminders ----------------------------------------------------
    def _reminders(self) -> list:
        return list(self._api._settings.get("assistant", "reminders", []) or [])

    def _save_reminders(self, rems: list):
        self._api._settings.update("assistant", {"reminders": rems})

    def _add(self, text: str, due: float, repeat: str) -> dict:
        r = {"id": uuid.uuid4().hex[:8], "text": (text or "").strip() or "Reminder",
             "due": float(due), "repeat": repeat, "created": time.time()}
        with self._rlock:
            rems = self._reminders()
            rems.append(r)
            self._save_reminders(rems)
        return {"ok": True, "reminder": r, "when": self.human_when(r)}

    def add_reminder(self, text: str, when: str) -> dict:
        due, repeat = parse_when(when or "", datetime.now())
        if due is None:
            return {"ok": False, "error": "I couldn't read that time. Try 'in 20 minutes', "
                                          "'at 8am', 'tomorrow 9am', or 'every weekday at 8:30'."}
        return self._add(text, due, repeat)

    def add_reminder_from_sentence(self, sentence: str) -> dict:
        """Parse a spoken/typed 'remind me ...' line into (task, time)."""
        s = (sentence or "").strip()
        s = re.sub(r"^\s*(jarvis[,\s]+)?(please\s+)?", "", s, flags=re.I)
        s = re.sub(r"^(set (a |an )?(reminder|timer|alarm)( for| to)?|remind me( to| that| about)?)\s*",
                   "", s, flags=re.I)
        due, repeat, span = find_time(s, datetime.now())
        if due is None:
            return {"ok": False, "error": "no time"}
        task = (s[:span[0]] + " " + s[span[1]:]) if span else s
        task = re.sub(r"\s+", " ", task).strip(" ,.")
        task = re.sub(r"\b(at|in|on|to|that|about)\s*$", "", task).strip(" ,.")
        return self._add(task or "Reminder", due, repeat)

    def list_reminders(self) -> list:
        out = []
        for r in sorted(self._reminders(), key=lambda x: x.get("due", 0)):
            out.append({"id": r.get("id"), "text": r.get("text"), "repeat": r.get("repeat", "none"),
                        "due": r.get("due"), "when": self.human_when(r)})
        return out

    def remove_reminder(self, rid: str) -> bool:
        with self._rlock:
            rems = [r for r in self._reminders() if r.get("id") != rid]
            self._save_reminders(rems)
        return True

    def human_when(self, r: dict) -> str:
        due = datetime.fromtimestamp(r.get("due", 0))
        rep = r.get("repeat", "none")
        tm = due.strftime("%I:%M %p").lstrip("0")
        if rep == "daily":
            return f"every day at {tm}"
        if rep == "weekdays":
            return f"every weekday at {tm}"
        if rep == "weekly":
            return f"every {due.strftime('%A')} at {tm}"
        now = datetime.now()
        if due.date() == now.date():
            return f"today at {tm}"
        if due.date() == (now + timedelta(days=1)).date():
            return f"tomorrow at {tm}"
        return due.strftime("on %a %d %b at ") + tm

    def _check_reminders(self, now: float):
        # Decide which reminders fire and persist the updated list atomically (under
        # the lock, so a concurrent UI add/remove can't clobber it), THEN fire the
        # notifications outside the lock — speaking/toasting must not hold it.
        with self._rlock:
            rems = self._reminders()
            due = [r for r in rems if float(r.get("due", 0)) <= now]
            if not due:
                return
            keep = [r for r in rems if float(r.get("due", 0)) > now]
            for r in due:
                nxt = self._advance(r, now)
                if nxt:
                    keep.append(nxt)
            self._save_reminders(keep)
        for r in due:
            self._fire_reminder(r)

    def _advance(self, r: dict, now: float):
        rep = r.get("repeat", "none")
        if rep == "none":
            return None
        due = float(r.get("due", now))
        guard = 0
        while due <= now and guard < 4000:
            guard += 1
            if rep == "weekly":
                due += 7 * 86400
            else:
                due += 86400
                if rep == "weekdays":
                    while datetime.fromtimestamp(due).weekday() >= 5:
                        due += 86400
        nr = dict(r)
        nr["due"] = due
        return nr

    def _fire_reminder(self, r: dict):
        text = r.get("text") or "Reminder"
        notify.notify(f"{self._name()} — reminder", text)
        self._speak(f"Reminder: {text}")
        try:
            self._api._emit("reminder", text=text, id=r.get("id"))
        except Exception:
            pass

    # --- briefing -----------------------------------------------------
    def briefing(self, speak: bool = True) -> str:
        h = datetime.now().hour
        part = "Good morning" if h < 12 else "Good afternoon" if h < 18 else "Good evening"
        addr = self._address()
        lines = [f"{part}{', ' + addr if addr else ''}."]

        try:
            he = sysmon.health()
            hb = []
            if he.get("gpu_temp") is not None:
                hb.append(f"GPU {he['gpu_temp']}°C at {he.get('gpu_util', 0)}%")
            if he.get("vram_total"):
                hb.append(f"VRAM {he['vram_used']} of {he['vram_total']} MB")
            if he.get("ram_pct") is not None:
                hb.append(f"system RAM {he['ram_pct']}%")
            if he.get("disk_free_gb") is not None:
                hb.append(f"{he['disk_free_gb']} GB free on C")
            if hb:
                lines.append("System: " + "; ".join(hb) + ".")
        except Exception:
            pass

        try:
            # Use the same "stopped -> None" rule the UI status does, so the briefing
            # never claims a model is loaded after idle-unload has released it.
            loaded = self._api._status().get("model_id")
            lines.append(f"Model {loaded} is loaded." if loaded
                         else "No model is loaded right now.")
        except Exception:
            pass

        up = [r for r in self.list_reminders()][:4]
        if up:
            lines.append("Reminders: " + "; ".join(f"{r['text']} ({r['when']})" for r in up) + ".")
        else:
            lines.append("No reminders set.")

        text = " ".join(lines)
        if speak:
            self._speak(text)
        try:
            self._api._emit("briefing", text=text)
        except Exception:
            pass
        return text

    def _check_scheduled_briefing(self, now: float):
        t = (self._s("briefing_time", "") or "").strip()
        if not t:
            return
        try:
            hh, mm = (int(x) for x in t.split(":")[:2])
        except Exception:
            return
        dt = datetime.now()
        if dt.hour == hh and dt.minute == mm and (now - self._last_briefing) >= 90:
            self._last_briefing = now
            self.briefing(speak=True)

    # --- health alerts ------------------------------------------------
    def _check_health(self, now: float):
        if not self._s("health_alerts", False):
            return
        try:
            he = sysmon.health()
        except Exception:
            return
        th = self._s("health", {}) or {}
        gpu_t = float(th.get("gpu_temp_c", 85))
        vram_p = float(th.get("vram_pct", 96))
        ram_p = float(th.get("ram_pct", 92))
        disk_g = float(th.get("disk_free_gb", 10))
        alerts = []
        if he.get("gpu_temp") is not None and he["gpu_temp"] >= gpu_t:
            alerts.append(("gpu_temp", f"GPU temperature is {he['gpu_temp']} degrees."))
        if he.get("vram_total") and (he["vram_used"] / he["vram_total"] * 100) >= vram_p:
            alerts.append(("vram", "Video memory is nearly full."))
        if he.get("ram_pct") is not None and he["ram_pct"] >= ram_p:
            alerts.append(("ram", f"System memory is at {he['ram_pct']} percent."))
        if he.get("disk_free_gb") is not None and he["disk_free_gb"] <= disk_g:
            alerts.append(("disk", f"Only {he['disk_free_gb']} gigabytes free on drive C."))
        speak = self._s("health_speak", True)
        for key, msg in alerts:
            if now - self._alert_cooldown.get(key, 0) >= 600:   # 10-min debounce per kind
                self._alert_cooldown[key] = now
                notify.notify(f"{self._name()} — system", msg)
                if speak:
                    self._speak(msg)

    # --- status for the settings tab ----------------------------------
    def status(self) -> dict:
        return {"name": self._name(), "address": self._address(),
                "reminders": self.list_reminders(),
                "briefing_time": self._s("briefing_time", "") or "",
                "health_alerts": bool(self._s("health_alerts", False))}
