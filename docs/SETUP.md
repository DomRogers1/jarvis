# Jarvis setup guide

This walks you through getting Jarvis running on a fresh Windows PC. It's a
developer-style setup: you'll install Python, create a virtual environment, add a
llama.cpp engine, and download at least one model. Expect 30–60 minutes the first
time (most of it is downloads).

If anything here is unclear, the original author's working machine used the exact
versions pinned in `requirements.txt` and the engine noted below.

---

## 1. Prerequisites

Install these first:

1. **Windows 10/11, 64-bit.**
2. **An NVIDIA GPU + current driver** — strongly recommended. The LLM runs far faster
   on a GPU. A CPU-only machine works but is slow (see the CPU note in step 3).
3. **Python 3.14 (64-bit)** — from [python.org](https://www.python.org/downloads/).
   Tick *"Add python.exe to PATH"* during install. Verify: `py -3.14 --version`.
4. **Git** — from [git-scm.com](https://git-scm.com/download/win).
5. **Microsoft Edge WebView2 Runtime** — already present on Windows 11. If the app
   window is blank on Windows 10, install the *Evergreen Runtime* from Microsoft.

Only needed if you want to **build the engine yourself** (step 3, option B):
- **CUDA Toolkit** (matching your driver) and **Visual Studio 2022 Build Tools**
  with the "Desktop development with C++" workload.

---

## 2. Get the code and Python environment

```powershell
git clone <your-repo-url> Jarvis
cd Jarvis

py -3.14 -m venv .venv
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\python -m pip install -r requirements.txt
```

> **CPU-only machine?** You can delete the four `nvidia-*` lines from
> `requirements.txt` before installing; voice input will run on CPU.

---

## 3. Add the llama.cpp engine

Jarvis expects the engine in an `engine\` folder at the repo root, containing
`llama-server.exe` and its DLLs. Pick one option:

**Option A — download a prebuilt release (easiest).**
1. Go to the [llama.cpp releases](https://github.com/ggml-org/llama.cpp/releases).
2. Download a recent **Windows CUDA** build (e.g. `llama-*-bin-win-cuda-x64.zip`) that
   matches your CUDA version — or a `win-cpu` build if you have no NVIDIA GPU.
3. Unzip it and copy the contents (including `llama-server.exe` and all `.dll` files)
   into `Jarvis\engine\`.

**Option B — build from source.**
Requires the CUDA Toolkit + VS Build Tools from step 1. A helper script is included:
```powershell
# edit the script first if your GPU architecture differs
.\src\build_llama.ps1
```
The original build used llama.cpp **b13000** (commit `8b8de44`), CUDA 13.5, compiled
for `sm_120` (RTX 50-series). Any reasonably recent llama.cpp with the
OpenAI-compatible `llama-server` works; match the compute capability to your GPU.

Verify the engine runs:
```powershell
.\engine\llama-server.exe --version
```

---

## 4. Download at least one model

Models are **GGUF** files from [Hugging Face](https://huggingface.co). Put them in a
`models\` folder at the repo root (or anywhere — you point Jarvis at the folder in
Settings).

Good general-purpose starting points (any GGUF works):
- A small, fast model to confirm everything works, e.g. a 7–8B `Q4_K_M` GGUF.
- Larger coding/general models if your GPU has the VRAM for them.

The author's machine (RTX 50-series, 16 GB VRAM, 32 GB RAM) ran these well:

| Model | Quant / size | Notes |
|---|---|---|
| gpt-oss 20B | Q4_K_M, ~15 GB | Fast general MoE model |
| Qwen3/Qwen "35B-A3B" MoE | ~29 GB | Strong coder (MoE, some experts in RAM) |
| Devstral Small 24B | Q4_K_M, ~13 GB | Coding, fits 16 GB at 12K context |
| Gemma 3/4 ~27–31B | i1-Q4_K_M, ~17 GB | Larger; partly in system RAM |

Tips:
- **Check the SHA256** of each download against Hugging Face's published hash.
- Pick quant sizes that fit your VRAM. As a rough guide, the model file should be a
  bit smaller than your VRAM for full-GPU speed; larger models spill into system RAM
  and run slower.
- For **vision** (screenshots), you need a vision-capable model **plus** its matching
  `mmproj-*.gguf` file in the same folder.

---

## 5. Run it

**Quick dev run (no packaging):**
```powershell
.venv\Scripts\python -I src\app\run_localai.py
```

**Or build the standalone app** (recommended once it works):
```powershell
.\src\build_app.ps1 -DistRoot .\dist
.\dist\Jarvis\Jarvis.exe
```

On first launch:
1. Open **Settings → Models**, add your `models` folder, and let it scan.
2. Pick a model and send a message — you should see a streamed reply.
3. Leave the picker on **Auto** to let Jarvis route coding vs. general prompts.

Your chats, settings and logs are stored in a local `data\` folder (never committed).

---

## 6. Optional extras

- **Voice output (TTS):** download a [Piper voice](https://github.com/rhasspy/piper/blob/master/VOICES.md)
  (`.onnx` + `.onnx.json`) into `voices\piper\`, then enable it in **Settings → Voice output**.
- **Voice input (STT):** enable **Settings → Voice input**. The Whisper model downloads
  on first use (or place it under `voices\whisper\`). Say the wake word or use push-to-talk.
- **Phone remote:** **Settings → Remote (phone)** serves a small page you can open from
  your phone over [Tailscale](https://tailscale.com). It's token-gated and bound to your
  private network — never exposed to the public internet. You sign in to Tailscale
  yourself. See **Setting up phone access** below for the one-time firewall step.
- **PC Agent / autonomous mode:** **Settings → PC Agent**. Off by default. Add the
  folders it may touch; destructive actions ask first unless you turn on autonomous
  mode. Keep the kill switch in mind for long unattended runs.

### Setting up phone access (remote over Tailscale)

The remote page is served over [Tailscale](https://tailscale.com), a private mesh VPN, so
your phone reaches your PC directly and nothing is ever exposed to the public internet.

1. **Install Tailscale on both devices** and sign in to the *same* account on your PC and
   your phone (tailscale.com). You do this yourself — Jarvis never logs in for you.
2. In Jarvis, open **Settings → Remote (phone)**, turn it on, and leave the bind mode on
   **Tailscale**.
3. **Open the Windows Firewall for the remote port (one time).** Windows blocks incoming
   connections by default, so even with Tailscale working the phone can't reach the PC
   until you add an inbound rule. In PowerShell, run this and approve the admin (UAC)
   prompt — it allows **only** TCP port 8765, **only** from your own tailnet
   (`100.64.0.0/10`), **only** on the Private profile:
   ```powershell
   Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile','-Command',"New-NetFirewallRule -DisplayName 'Jarvis Remote (Tailscale)' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8765 -Profile Private -RemoteAddress 100.64.0.0/10"
   ```
   (Using a different port? Change `8765` to match Settings → Remote. To remove the rule
   later: `Remove-NetFirewallRule -DisplayName 'Jarvis Remote (Tailscale)'`.)
4. **Open the link on the phone by scanning the QR code** in Settings → Remote — don't
   hand-type it. The link carries a long access token; typing it, or *tapping* a copy of it
   (which can silently drop the `?k=...` part), almost always mangles it and you'll see
   "Unauthorized". Scanning the QR is the reliable way.
5. Press **Test connection** in Settings → Remote any time. It checks Tailscale, the bind
   address, the firewall rule, and token lockouts, and tells you exactly what to fix.

> **"Unauthorized" even with the right link?** After 8 bad token attempts the server locks
> that device out for 5 minutes. Toggle remote access off and on (clears it instantly),
> then scan the QR again.

---

## 7. Verify it's fully offline (optional but recommended)

1. Turn off Wi-Fi / unplug Ethernet. Confirm: `Test-NetConnection 1.1.1.1 -Port 443`
   reports `TcpTestSucceeded : False`.
2. Launch Jarvis, pick a model, send a message — it still replies.
3. While it runs, check it makes no external connections:
   ```powershell
   Get-NetTCPConnection -OwningProcess (Get-Process Jarvis,llama-server,msedgewebview2 -ErrorAction SilentlyContinue).Id -ErrorAction SilentlyContinue |
     Where-Object { $_.RemoteAddress -notin '127.0.0.1','::1','0.0.0.0','::' } |
     Format-Table RemoteAddress,RemotePort,State
   ```
   It should print nothing.
4. For a hard lock, **Settings → Network → "Add firewall rules"** blocks outbound
   traffic for the app and engine at the OS level (asks for admin once).

---

## Troubleshooting

- **Blank window** → install the Edge WebView2 Runtime (step 1.5).
- **Model won't load / out of memory** → use a smaller quant, or a model that fits
  your VRAM; close other GPU apps.
- **`llama-server.exe` missing / won't start** → re-check step 3; make sure every DLL
  from the release zip is in `engine\`, and the build matches your GPU/CUDA.
- **Voice input errors** → confirm a microphone is set as the default input device;
  on CPU-only machines the first transcription is slow while the model loads.
- **Slow generation** → you're likely running on CPU or spilling a too-large model
  into system RAM. Use a smaller model or a GPU build.
