# NOT_RUN until M7. -Live requires the isolated XINGYUN fixture. See README.md.
param([switch]$Live, [switch]$Outage, [string]$Python='python')
$ErrorActionPreference = 'Stop'
if ($Outage -and !$Live) { throw 'Use -Live -Outage with a dedicated Nacos instance' }
$run = Join-Path $PSScriptRoot ('.demo-runtime/m4-' + [guid]::NewGuid().ToString('N'))
$wheelhouse = Join-Path $run 'dist'
$build = Join-Path $run 'build/Scripts/python.exe'
$installed = Join-Path $run 'installed/Scripts/python.exe'
$starter = Join-Path $PSScriptRoot 'mercury-mcp-server-python-starter'
$example = Join-Path $PSScriptRoot 'examples/order-mcp-server-python'
$poc = Join-Path $PSScriptRoot 'python-mcp-server-poc'
$oldPythonPath = $env:PYTHONPATH
$oldLive = $env:MERCURY_M4_LIVE
$oldOutage = $env:MERCURY_M4_OUTAGE
$oldProxy = $env:no_grpc_proxy

function Invoke-M4Python([string]$Executable, [string[]]$Arguments) {
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) { throw "M4 command failed with exit code $LASTEXITCODE" }
}

[void][IO.Directory]::CreateDirectory($wheelhouse)
Push-Location $run
try {
    # pip must resolve dependencies in this venv even when the caller runs Playwright.
    $env:PYTHONPATH = $null
    $env:MERCURY_M4_LIVE = $null
    $env:MERCURY_M4_OUTAGE = $null
    Invoke-M4Python $Python @('-m','venv','build','installed')
    Invoke-M4Python $build @('-m','pip','install','build==1.2.2.post1','setuptools==75.8.0','wheel==0.45.1')
    Invoke-M4Python $build @('-m','build','--no-isolation','--outdir',$wheelhouse,$starter)
    foreach ($project in @($example,$poc)) {
        Invoke-M4Python $build @('-m','build','--no-isolation','--wheel','--outdir',$wheelhouse,$project)
    }
    $wheels = @(Get-ChildItem -LiteralPath $wheelhouse -Filter '*.whl' | ForEach-Object { $_.FullName })
    if ($wheels.Count -ne 3) { throw 'Expected Starter, order and demo Wheels' }
    Invoke-M4Python $installed (@('-m','pip','install','pytest==9.2.0') + $wheels)
    Invoke-M4Python $installed @('-m','pip','check')
    Invoke-M4Python $installed @('-I','-c','import mercury_mcp, order_server; print(mercury_mcp.__file__, order_server.__file__)')
    if ($Live) {
        $env:MERCURY_M4_LIVE = 'isolated'
        $env:no_grpc_proxy = (@($oldProxy,'127.0.0.1','localhost') | Where-Object { $_ }) -join ','
        if ($Outage) { $env:MERCURY_M4_OUTAGE = 'isolated' }
    }
    Invoke-M4Python $installed @('-I','-m','pytest','-s','-ra','-c',"$starter/pyproject.toml",
        "--junitxml=$run/results.xml","--basetemp=$run/pytest","$starter/tests","$poc/tests")
} finally {
    $env:PYTHONPATH = $oldPythonPath
    $env:MERCURY_M4_LIVE = $oldLive
    $env:MERCURY_M4_OUTAGE = $oldOutage
    $env:no_grpc_proxy = $oldProxy
    Pop-Location
    Write-Output "M4 isolated build and logs: $run"
}
