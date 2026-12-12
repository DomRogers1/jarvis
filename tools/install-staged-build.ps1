# Replaces C:\LocalAI\dist\Jarvis with the newer build in C:\LocalAI\dist-staging\Jarvis.
# Close Jarvis first. Your chats, settings and models (in C:\LocalAI\data and \models) are untouched.
$ErrorActionPreference = 'Stop'
$src = 'C:\LocalAI\dist-staging\Jarvis'
$dst = 'C:\LocalAI\dist\Jarvis'
if (-not (Test-Path "$src\Jarvis.exe")) { throw "No staged build found in $src" }
if (Get-Process Jarvis -ErrorAction SilentlyContinue) { throw "Jarvis is still running. Close it and run this again." }
$old = "$dst.old"
if (Test-Path $old) { Remove-Item $old -Recurse -Force }
Rename-Item $dst (Split-Path $old -Leaf)          # keep the previous build until the new one is in place
Move-Item $src $dst
Remove-Item $old -Recurse -Force
Remove-Item 'C:\LocalAI\dist-staging' -Recurse -Force -ErrorAction SilentlyContinue
"Installed the new build: $dst\Jarvis.exe"
