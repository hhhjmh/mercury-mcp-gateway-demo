param([switch]$Live, [string]$Python='python')
$ErrorActionPreference='Stop'
$DemoRoot=$PSScriptRoot
. (Join-Path $DemoRoot 'demo-tools.ps1')
Push-Location $DemoRoot
try {
    & (Join-Path $DemoRoot 'm1-checks.ps1') -M5
    if ($Live) {
        if ($env:MERCURY_M5_LIVE -ne 'isolated') { throw 'M5 requires a fresh, isolated Nacos. See README.' }
        $jdk=Find-DemoJdk
        & $Python 'checks/m5/live.py' $jdk.executable
        if ($LASTEXITCODE) { throw 'M5 live checks failed' }
    } else {
        Write-Output 'M5 Live NOT_RUN'
    }
} finally { Pop-Location }
