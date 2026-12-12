# Downloads the remaining models one at a time, after the Devstral download finishes.
$devPart = 'C:\LocalAI\models\devstral-small-2-24b\Huihui-Devstral-Small-2-24B-Instruct-2512-abliterated-Q4_K_M.gguf.part'
while (Test-Path $devPart) { Start-Sleep 15 }

$queue = @(
  @{ Repo='huihui-ai/Huihui-gpt-oss-20b-BF16-abliterated-v2'; File='GGUF/Huihui-gpt-oss-20b-BF16-abliterated-v2-Q4_K_M.gguf'; Folder='gpt-oss-20b-v2' },
  @{ Repo='mradermacher/Huihui-gemma-4-31B-it-abliterated-v2-i1-GGUF'; File='Huihui-gemma-4-31B-it-abliterated-v2.i1-Q4_K_M.gguf'; Folder='gemma-4-31b-v2' },
  @{ Repo='orcarouter/Qwen4-35B-A3B-abliterated-GGUF'; File='Qwen4-35B-A3B-abliterated-Mix-31G.gguf'; Folder='qwen4-35b-a3b' }
)
foreach ($q in $queue) {
  "=== $(Get-Date -Format T) start $($q.File)"
  & C:\LocalAI\tools\download-model.ps1 @q 2>$null | Select-Object -Last 1
}
"=== $(Get-Date -Format T) queue finished"
