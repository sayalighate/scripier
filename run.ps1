# Discover new company boards, then scrape. No browser, no installs.
# Usage: .\run.ps1            (full run)
#        .\run.ps1 -SkipDiscover
param([switch]$SkipDiscover)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$py = if (Get-Command python -ErrorAction SilentlyContinue) { 'python' } else { 'py' }
if (-not $SkipDiscover) { & $py -m scraper discover; if ($LASTEXITCODE) { exit $LASTEXITCODE } }
& $py -m scraper run
exit $LASTEXITCODE
