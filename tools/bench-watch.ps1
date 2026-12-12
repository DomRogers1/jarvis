# Benchmarks each model as soon as its download completes (unattended).
$py = 'C:\LocalAI\.venv\Scripts\python.exe'
$models = @(
  @{ Name='devstral'; File='C:\LocalAI\models\devstral-small-2-24b\Huihui-Devstral-Small-2-24B-Instruct-2512-abliterated-Q4_K_M.gguf' },
  @{ Name='gpt-oss';  File='C:\LocalAI\models\gpt-oss-20b-v2\Huihui-gpt-oss-20b-BF16-abliterated-v2-Q4_K_M.gguf' },
  @{ Name='gemma';    File='C:\LocalAI\models\gemma-4-31b-v2\Huihui-gemma-4-31B-it-abliterated-v2.i1-Q4_K_M.gguf' },
  @{ Name='qwen4';    File='C:\LocalAI\models\qwen4-35b-a3b\Qwen4-35B-A3B-abliterated-Mix-31G.gguf' }
)
$deadline = (Get-Date).AddHours(8)
foreach ($m in $models) {
  while (-not (Test-Path $m.File) -and (Get-Date) -lt $deadline) { Start-Sleep 30 }
  if (-not (Test-Path $m.File)) { "=== $($m.Name): file never arrived"; continue }
  "=== $(Get-Date -Format T) benchmarking $($m.Name)"
  & $py -I C:\LocalAI\tools\bench_model.py $m.Name *> "C:\LocalAI\build\bench_$($m.Name).log"
  "=== $($m.Name) exit $LASTEXITCODE :: " + ((Get-Content "C:\LocalAI\build\bench_$($m.Name).log" | Select-String 'RESULT|LOAD FAILED|FALLBACK') -join ' | ')
}
"=== all done $(Get-Date -Format T)"
