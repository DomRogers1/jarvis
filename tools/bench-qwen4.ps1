# Qwen4 speed benchmark — RUN ONLY WHEN THE GPU IS FREE
#   (stop Jarvis and any standalone llama-server first; nothing else should hold VRAM).
# Measures text-generation tok/s across the MoE-offload / KV-quant levers via llama-bench,
# to find the fastest config that still fits the RTX 5060 Ti 16 GB.
# Current profile baseline: ngl 999, --n-cpu-moe 15, q8_0 KV, ~39 tok/s.
# NOTE: llama-bench writes its CUDA/load banner to stderr. Do NOT use 2>&1 on it
# (PS 5.1 wraps native stderr as NativeCommandError); and keep EAP Continue so a
# stderr banner or a single OOM config can't abort the whole sweep.
$ErrorActionPreference = 'Continue'
$engine = 'C:\LocalAI\dist\Jarvis\engine\llama-bench.exe'
$model  = 'C:\LocalAI\models\qwen4-35b-a3b\Qwen4-35B-A3B-abliterated-Mix-31G.gguf'
$out    = 'C:\LocalAI\tools\qwen4-bench-results.txt'

"== Qwen4 bench $(Get-Date -Format s) ==" | Tee-Object $out
"engine: $engine" | Tee-Object -Append $out
& $engine --version | Tee-Object -Append $out

# Lever 1 — n-cpu-moe sweep at q8_0 KV (fewer experts offloaded to CPU = faster, if it fits VRAM).
"`n--- q8_0 KV, ncmoe 15,13,11,9 ---" | Tee-Object -Append $out
& $engine -m $model -ngl 999 -fa 1 -ctk q8_0 -ctv q8_0 -p 512 -n 128 -ncmoe 15,13,11,9 | Tee-Object -Append $out

# Lever 2 — q4_0 KV frees VRAM, so we can push ncmoe lower (keep more experts on GPU).
"`n--- q4_0 KV, ncmoe 13,11,9,7 ---" | Tee-Object -Append $out
& $engine -m $model -ngl 999 -fa 1 -ctk q4_0 -ctv q4_0 -p 512 -n 128 -ncmoe 13,11,9,7 | Tee-Object -Append $out

"`nDONE -> $out"
# NOTE: llama-bench measures the BASE model only (no MTP speculative decoding, which is a
# server-only feature). Real Jarvis tok/s = this + the spec-decode speedup. After picking the
# best ncmoe/KV here, A/B these SERVER-level levers with timed /v1/chat/completions calls:
#   * --moe-cache-mib <N>        GPU-side cache for CPU-kept experts (use leftover VRAM) — NEW, not in profile
#   * --load-mode none           engine warns mmap is slow for CPU-overridden tensors (RAM permitting; 32 GB total)
#   * --spec-draft-n-max 3       vs current 2 (more drafted tokens/step if acceptance is high)
#   * -ub 1024 / -b 4096         faster prompt prefill (helps agentic/long-prompt workflows)
