# Builds pinned llama.cpp with CUDA for RTX 50-series (sm_120) into C:\LocalAI\engine.
# 'Continue': native tools write progress to stderr, which PS 5.1 would treat as fatal.
# Failures are caught via $LASTEXITCODE checks below.
$ErrorActionPreference = 'Continue'
$LLAMA_TAG = 'b13000'   # pinned (must be >= b12973)
$src = 'C:\LocalAI\src\llama.cpp'
$bld = 'C:\LocalAI\build\llama'
$out = 'C:\LocalAI\engine'

$tag = git -C $src describe --tags --exact-match 2>$null
if ($tag -ne $LLAMA_TAG) { throw "llama.cpp checkout is '$tag', expected $LLAMA_TAG" }

# Visual Studio x64 developer environment
$vs = & "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
Import-Module "$vs\Common7\Tools\Microsoft.VisualStudio.DevShell.dll"
Enter-VsDevShell -VsInstallPath $vs -SkipAutomaticLocation -DevCmdArguments '-arch=x64 -host_arch=x64' | Out-Null

$cuda = $env:CUDA_PATH
if (-not $cuda) { $cuda = (Get-ChildItem 'C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA' | Sort-Object Name -Descending | Select-Object -First 1).FullName }
$env:Path = "$cuda\bin;$cuda\bin\x64;$env:Path"
& "$cuda\bin\nvcc.exe" --version | Select-Object -Last 2

cmake -S $src -B $bld -G Ninja `
  -DCMAKE_BUILD_TYPE=Release `
  -DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=120 -DGGML_CUDA_NCCL=OFF `
  -DGGML_NATIVE=ON `
  -DLLAMA_OPENSSL=OFF -DLLAMA_USE_PREBUILT_UI=OFF -DLLAMA_BUILD_UI=OFF -DLLAMA_CONNECT=OFF `
  -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_SERVER=ON -DLLAMA_BUILD_TOOLS=ON `
  "-DCMAKE_CUDA_COMPILER=$cuda\bin\nvcc.exe"
if ($LASTEXITCODE -ne 0) { throw 'cmake configure failed' }
cmake --build $bld --config Release -j 16 --target llama-server llama-bench llama-cli
if ($LASTEXITCODE -ne 0) { throw 'build failed' }

New-Item -ItemType Directory -Force $out | Out-Null
Copy-Item "$bld\bin\*.exe", "$bld\bin\*.dll" $out -Force
# CUDA runtime DLLs, so the engine runs without the toolkit on PATH
foreach ($pat in 'cudart64_*.dll', 'cublas64_*.dll', 'cublasLt64_*.dll') {
  Get-ChildItem "$cuda\bin", "$cuda\bin\x64" -Filter $pat -ErrorAction SilentlyContinue | Copy-Item -Destination $out -Force
}
Set-Content "$out\VERSION.txt" "llama.cpp $LLAMA_TAG ($(git -C $src rev-parse HEAD)), CUDA $(Split-Path $cuda -Leaf), sm_120"
Get-ChildItem $out | Select-Object Name, @{n='MB';e={[math]::Round($_.Length/1MB,1)}} | Format-Table -AutoSize
