param([switch]$Live, [string]$Python='python')
$ErrorActionPreference='Stop'
$DemoRoot=$PSScriptRoot
. (Join-Path $DemoRoot 'demo-tools.ps1')
Push-Location $DemoRoot
try {
    if ($Live -and $env:MERCURY_M6_LIVE -ne 'isolated') { throw 'M6 requires a fresh isolated Nacos. See V2.0_ADMIN_GUIDE.' }
    & (Join-Path $DemoRoot 'm1-checks.ps1') -M6
    if ($Live) {
        $jdk=Find-DemoJdk
        & $Python 'checks/m6/governance.py' $jdk.executable
        if ($LASTEXITCODE) { throw 'M6 live checks failed' }
    } else { Write-Output 'M6 Live NOT_RUN' }
    Write-Output 'M6-03 browser NOT_RUN. Follow docs/V2.0_ADMIN_GUIDE.md'
} finally { Pop-Location }
