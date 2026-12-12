# Jarvis — a fully offline desktop AI assistant

Jarvis is a private, **offline-first** AI chat app for Windows. It runs open-weight
language models locally with [llama.cpp](https://github.com/ggml-org/llama.cpp), so
your conversations never leave your PC. No account, no cloud, no telemetry — by
default it actively blocks all outbound network traffic from itself.

> **Heads up — this is a developer-style install, not a one-click app.**
> You need Windows, ideally an NVIDIA GPU, Python, a llama.cpp engine build, and a
> few GB of model files. Budget 30–60 minutes the first time. Full instructions are
> in **[docs/SETUP.md](docs/SETUP.md)**.

## What it does

- **Local chat** with multiple models and an **auto-router** that sends coding
  questions to your best coder and general questions to your fastest model.
- **Offline by design** — the model server binds to `127.0.0.1` only, an in-app
  guard blocks outbound connections, and there's an optional Windows Firewall lock.
- **Voice** — speak to it (wake word + push-to-talk, Whisper) and have it speak back
  (Piper TTS), including an optional continuous back-and-forth conversation mode.
- **PC Agent** — with your permission, it can read/write files, run shell commands,
  and build software inside folders you allow. Every action is logged, destructive
  actions ask first, and there's a kill switch.
- **Work-until-done** autonomous mode for long unattended tasks, with a time budget
  and an optional "done when this command passes" verification gate.
- **Vision** (screenshots → a vision-capable model), **persistent memory**,
  **clipboard history**, **folder watching**, **file search**, a **tray + HUD**,
  global hotkeys, **native notifications**, and an optional **phone remote** you can
  reach over Tailscale.
- A **JARVIS-style persona**, spoken boot greeting, reminders/timers, a scheduled
  daily briefing, and system-health alerts.

## Requirements (short version)

| Need | Detail |
|---|---|
| OS | Windows 10/11, 64-bit |
| GPU | NVIDIA GPU strongly recommended (CUDA). CPU-only works but is slow. |
| Python | 3.14, 64-bit |
| Engine | A llama.cpp `llama-server` build (download a release or build it) |
| Models | One or more GGUF model files from Hugging Face |
| Runtime | Microsoft Edge WebView2 (preinstalled on Windows 11) |

## Quick start

```powershell
git clone <your-repo-url> Jarvis
cd Jarvis
py -3.14 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

Then follow **[docs/SETUP.md](docs/SETUP.md)** to add the llama.cpp engine and at
least one model, and to run or build the app.

## Privacy & safety

- Nothing is sent anywhere by default; verify it yourself with the offline checks in
  docs/SETUP.md.
- The **PC Agent** and **autonomous mode** can run real commands on your computer.
  They are **off by default**, confined to folders you explicitly allow, and logged.
  Only enable them for tasks and folders you trust, and keep the kill switch in mind.
- You are responsible for how you use the models and the agent. Respect the licenses
  of any models you download and the terms of any service or software you point it at.

## License

MIT — see [LICENSE](LICENSE). The llama.cpp engine is MIT-licensed separately and is
not included here. Models you download have their own licenses.
