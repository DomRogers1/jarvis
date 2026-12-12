"""Windows toast notifications with no extra dependencies.

Uses the built-in WinRT ToastNotificationManager through PowerShell, so nothing
needs installing and nothing leaves the machine. Falls back silently if toast
delivery is unavailable (e.g. notifications disabled in Windows settings).
"""
import subprocess
import threading

_APP_ID = "Jarvis.LocalAI"

_PS_TEMPLATE = r"""
$ErrorActionPreference = 'Stop'
try {{
  [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
  [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
  $template = [Windows.UI.Notifications.ToastTemplateType]::ToastText02
  $xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent($template)
  $texts = $xml.GetElementsByTagName('text')
  $texts.Item(0).AppendChild($xml.CreateTextNode({title})) | Out-Null
  $texts.Item(1).AppendChild($xml.CreateTextNode({message})) | Out-Null
  $toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
  [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{app_id}').Show($toast)
}} catch {{ }}
"""


def _ps_string(s: str) -> str:
    # single-quoted PowerShell literal; escape embedded single quotes
    return "'" + str(s).replace("'", "''") + "'"


def _send(title: str, message: str):
    script = _PS_TEMPLATE.format(title=_ps_string(title), message=_ps_string(message), app_id=_APP_ID)
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, text=True, timeout=15,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        pass


def notify(title: str, message: str):
    """Fire-and-forget toast; never blocks the caller or raises."""
    threading.Thread(target=_send, args=(title or "Jarvis", message or ""), daemon=True).start()
