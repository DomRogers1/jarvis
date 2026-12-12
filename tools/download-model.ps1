<#  Download exactly one .gguf file from Hugging Face into C:\LocalAI\models\<Folder>.
    Only .gguf/.safetensors names are accepted; nothing from the repo is executed.
    Uses your saved `hf auth login` for gated repos.  #>
param(
  [Parameter(Mandatory)] [string] $Repo,
  [Parameter(Mandatory)] [string] $File,
  [Parameter(Mandatory)] [string] $Folder
)
if ($File -notmatch '\.(gguf|safetensors)$') { throw "Refusing to download '$File': only .gguf/.safetensors allowed" }
$dest = "C:\LocalAI\models\$Folder"
New-Item -ItemType Directory -Force $dest | Out-Null
$out = Join-Path $dest (Split-Path $File -Leaf)
$url = "https://huggingface.co/$Repo/resolve/main/$File"
# Gated repos: send the token saved by `hf auth login` (read from its file, never printed).
$hdr = @()
$tokFile = Join-Path $env:USERPROFILE '.cache\huggingface\token'
if (Test-Path $tokFile) { $hdr = @('-H', "Authorization: Bearer $((Get-Content $tokFile -Raw).Trim())") }
# curl: resumable (-C -), retries, writes straight to disk. The huggingface_hub
# downloader stalled on this machine, so it is not used.
for ($i = 1; $i -le 20; $i++) {
  curl.exe -L --fail -C - --retry 5 --retry-delay 5 --speed-limit 10000 --speed-time 60 @hdr -o "$out.part" $url
  if ($LASTEXITCODE -eq 0) { break }
  Write-Host "curl exit $LASTEXITCODE, retrying ($i)..."; Start-Sleep 5
}
if ($LASTEXITCODE -ne 0) { throw "download failed: $File" }
Move-Item "$out.part" $out -Force
# Verify size + sha256 against the Hub's metadata
$meta = Invoke-RestMethod "https://huggingface.co/api/models/$Repo/paths-info/main" -Method Post -Body @{paths=$File} -Headers $(if ($hdr) { @{Authorization=$hdr[1].Substring(15)} } else { @{} })
$expect = $meta[0].lfs.oid
$got = (Get-FileHash $out -Algorithm SHA256).Hash.ToLower()
if ($expect -and $got -ne $expect) { throw "SHA256 mismatch for $File (got $got, expected $expect)" }
"DONE $out  sha256=$got verified=$([bool]$expect)"
