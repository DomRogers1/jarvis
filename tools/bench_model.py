"""Load one model through the app's own server manager, send test prompts, report speed.

Usage: python bench_model.py <substring of model id>
"""
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, r"C:\LocalAI\src\app")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")
from localai import model_scan, paths  # noqa: E402
from localai.server_manager import LlamaServer  # noqa: E402
from localai.settings_store import Settings  # noqa: E402

PROMPTS = [
    ("general", "In three sentences, explain why the sky is blue."),
    ("coding", "Write a Python function that returns the n-th Fibonacci number iteratively, with a docstring."),
]


def vram_used_mb():
    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True).stdout.strip()
    return int(out.splitlines()[0]) if out else -1


def main(needle):
    paths.ensure_dirs()
    s = Settings()
    models = [m for m in model_scan.scan(s.get("models", "scan_folders")) if needle.lower() in m["id"].lower()]
    if not models:
        sys.exit(f"no model matching {needle}")
    m = models[0]
    prof = s.profile(m["id"], m["filename"])
    print(f"MODEL  {m['id']}  ({m['size_bytes']/1e9:.1f} GB on {m['drive']} {m['drive_kind']})")
    srv = LlamaServer(s.get("general", "server_port", 8765))
    is_moe = any(k in m["id"].lower() for k in ("a3b", "gpt-oss"))
    attempts = [{}]  # profile as-is (auto fit) first
    attempts += [{"n_gpu_layers": "999", "n_cpu_moe": "99"}] if is_moe else \
                [{"n_gpu_layers": "48", "n_cpu_moe": "auto"}, {"n_gpu_layers": "36", "n_cpu_moe": "auto"}]
    for i, override in enumerate(attempts):
        t0 = time.time()
        try:
            srv.start(m["id"], m["path"], {**prof, **override}, timeout=900)
            if override:
                s.update_profile(m["id"], override)
                prof = {**prof, **override}
                print("FALLBACK used and saved:", override)
            break
        except Exception as e:
            print(f"LOAD FAILED (attempt {i+1}, {override or 'auto'}):", str(e)[-1500:])
            srv.stop()
    else:
        sys.exit(2)
    print(f"LOADED in {time.time()-t0:.1f}s  VRAM used {vram_used_mb()} MiB")
    print("ARGS  ", " ".join(srv.args[1:]))
    speeds = []
    try:
        for kind, prompt in PROMPTS:
            msgs = ([{"role": "system", "content": prof["system_prompt"]}] if prof["system_prompt"] else []) + \
                   [{"role": "user", "content": prompt}]
            content, reasoning, timings = "", "", {}
            t1 = time.time()
            for k, piece in srv.stream_chat(msgs, prof, threading.Event()):
                if k == "content":
                    content += piece
                elif k == "reasoning":
                    reasoning += piece
                else:
                    timings = piece
            gen = timings.get("predicted_per_second", 0)
            speeds.append(gen)
            print(f"\n--- {kind}: {timings.get('predicted_n')} tokens, {gen:.1f} tok/s gen, "
                  f"{timings.get('prompt_per_second', 0):.0f} tok/s prompt, {time.time()-t1:.1f}s wall"
                  + (f", {len(reasoning)} chars reasoning" if reasoning else ""))
            print(content.strip()[:600])
        print(f"\nPEAK VRAM {vram_used_mb()} MiB")
        avg = sum(speeds) / len(speeds)
        s.update_profile(m["id"], {"tok_s": round(avg, 1)})
        print(f"RESULT {m['id']}: {avg:.1f} tok/s (saved for router)")
    finally:
        srv.stop()


if __name__ == "__main__":
    main(sys.argv[1])
