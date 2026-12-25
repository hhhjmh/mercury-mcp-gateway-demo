# Run from a clean checkout in a dedicated pwsh process. See checks/m7/README.md.
param(
    [Parameter(Mandatory)][string]$NacosHome,
    [string[]]$Group = @("m3","java","python","m1","m4","outage","life","missing","sdk","legacy","updates","routes","m2","matrix"),
    [string]$Maven = "mvn.cmd",
    [string]$Python = "python.exe",
    [string]$Work = [IO.Path]::GetTempPath(),
    [string]$OfflineRepository
)
$ErrorActionPreference = "Stop"
if (!$IsWindows -or !$env:JAVA_HOME) { throw "Requires Windows, pwsh and JAVA_HOME (JDK 17)" }
$PSNativeCommandUseErrorActionPreference = $true
$pythonExe = (Get-Command $Python).Source
$env:M7_MVN = (Get-Command $Maven).Source
$env:Path = (Split-Path $env:M7_MVN) + ";" + $env:Path
$release = (Resolve-Path $NacosHome).Path
$base = Join-Path (Resolve-Path $Work).Path ("b-" + [guid]::NewGuid().ToString("N").Substring(0,8))
$src = Join-Path $base "s"
New-Item -ItemType Directory -Path $base,$src,"$base/tmp","$base/old","$base/repo" | Out-Null
Write-Host "M7-B isolated run at $base"
$env:TMP = "$base/tmp"
$env:TEMP = $env:TMP
$env:PYTHONUTF8 = "1"
$env:PYTHONUNBUFFERED = "1"
$env:M7_OLD = "$base/old/python-mcp-server-poc/src"
$env:MAVEN_ARGS = '"-Dmaven.repo.local=' + $base + '/repo"'
if ($OfflineRepository) {
    Get-ChildItem -LiteralPath $OfflineRepository | Where-Object Name -ne "demo" |
        Copy-Item -Recurse -Destination "$base/repo"
    $env:MAVEN_ARGS = "-o " + $env:MAVEN_ARGS
}
Push-Location $PSScriptRoot
try {
    git rev-parse HEAD
    git archive HEAD -o "$base/source.zip"
    tar -xf "$base/source.zip" -C $src
    if ($Group -contains "legacy") {
        git archive fe108e6 python-mcp-server-poc -o "$base/old.zip"
        tar -xf "$base/old.zip" -C "$base/old"
    }
    Set-Location $src
    & $env:M7_MVN -B -ntp -DskipTests package
    & $env:M7_MVN -B -ntp -DskipTests install -am -pl mercury-mcp-server-spring-boot-starter
    & $env:M7_MVN -B -ntp -DskipTests -f examples/order-mcp-server/pom.xml package
    pwsh -NoProfile -File ./m4-checks.ps1 -Python $pythonExe
    $installed = (Get-ChildItem .demo-runtime/m4-*/installed/Scripts/python.exe).FullName
    if ($Group -contains "java") { & $installed checks/m7/compat.py $base }
    & $installed checks/m7/launch.py $base $release @Group
} finally {
    Pop-Location
    Write-Host "Inspect redacted events and verify process ownership before cleaning $base"
}
