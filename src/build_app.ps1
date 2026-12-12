# Builds <DistRoot>\Jarvis\ (Jarvis.exe + engine\) with PyInstaller.
# Default C:\LocalAI\dist. Use -DistRoot C:\LocalAI\dist-staging to build while the app is open.
param([string] $DistRoot = 'C:\LocalAI\dist')
$ErrorActionPreference = 'Continue'  # native stderr must not be fatal in PS 5.1; exit codes are checked
$root = 'C:\LocalAI'
$py = "$root\.venv\Scripts\python.exe"
Push-Location "$root\src\app"
try {
    & $py -m PyInstaller --noconfirm --clean --distpath $DistRoot --workpath "$root\build\pyi" Jarvis.spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
} finally { Pop-Location }

$dist = "$DistRoot\Jarvis"
$eng = "$dist\engine"
New-Item -ItemType Directory -Force $eng | Out-Null
Copy-Item "$root\engine\*" $eng -Recurse -Force
"Built: $dist\Jarvis.exe"
"{0:N0} MB total" -f ((Get-ChildItem $dist -Recurse | Measure-Object Length -Sum).Sum / 1MB)
