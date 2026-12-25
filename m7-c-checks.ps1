# Dedicated local Windows run. Build once, then freeze the archive until all groups stop.
param(
    [Parameter(Mandatory)][string]$NacosHome,
    [ValidateSet('all','m5','identity','dual','adual','xdual','ajava','apython','xjava','xpython','launcher')]
    [string[]]$Group = @('all'),
    [string]$Maven='mvn.cmd',
    [string]$Python='python.exe',
    [string]$Work=[IO.Path]::GetTempPath(),
    [string]$OfflineRepository
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
if (!$IsWindows -or !$env:JAVA_HOME -or $env:PYTHONOPTIMIZE) { throw 'Use Windows pwsh and JDK 17 with Python assertions enabled' }
if (Get-ChildItem Env: | Where-Object Name -Match '^(MERCURY_|NACOS_|SPRING_|_JAVA_OPTIONS|JAVA_TOOL_OPTIONS|JDK_JAVA_OPTIONS)') {
    throw 'Use a clean process without service overrides'
}
$clock=[Diagnostics.Stopwatch]::StartNew()
$release=(Resolve-Path $NacosHome).Path
$mvn=(Get-Command $Maven).Source
$pythonExe=(Get-Command $Python).Source
$base=Join-Path (Resolve-Path $Work).Path ('c-'+[guid]::NewGuid().ToString('N').Substring(0,8))
$src="$base/s"
New-Item -Type Directory -Path $base,$src,"$base/tmp","$base/repo" | Out-Null
Write-Host "Private M7-C directory $base"
$env:TMP="$base/tmp"
$env:TEMP=$env:TMP
$env:PYTHONUTF8='1'
$env:MAVEN_ARGS='"-Dmaven.repo.local='+$base+'/repo"'
if ($OfflineRepository) {
    Get-ChildItem -LiteralPath $OfflineRepository | Where-Object Name -ne 'demo' | Copy-Item -Recurse -Destination "$base/repo"
    $env:MAVEN_ARGS='-o '+$env:MAVEN_ARGS
    $env:npm_config_offline='true'
}
$cases=@($Group | ForEach-Object { $_.ToLowerInvariant() })
if ($cases -contains 'all') { $cases=@('m5','identity','dual','ajava','apython','xjava','xpython','launcher') }
$required=@($cases | ForEach-Object { if ($_ -eq 'dual') { 'adual','xdual' } else { $_ } })
Push-Location $PSScriptRoot
try {
    git rev-parse HEAD
    git archive HEAD -o "$base/source.zip"
    tar -xf "$base/source.zip" -C $src
    Set-Location $src
    $prepared=$clock.ElapsedMilliseconds
    & $mvn -B -ntp -DskipTests package *> "$base/package.log"
    pwsh -NoProfile -File ./m5-checks.ps1 *> "$base/component.log"
    & $mvn -B -ntp -DskipTests install -am -pl mercury-mcp-server-spring-boot-starter *> "$base/install.log"
    & $mvn -B -ntp -DskipTests -f examples/order-mcp-server/pom.xml package *> "$base/order.log"
    pwsh -NoProfile -File ./m4-checks.ps1 -Python $pythonExe *> "$base/wheels.log"
    if ($cases -contains 'launcher') {
        npm.cmd --prefix admin-web ci --no-audit --no-fund *> "$base/node.log"
    }
    $installed=(Get-ChildItem .demo-runtime/m4-*/installed/Scripts/python.exe).FullName
    $built=$clock.ElapsedMilliseconds
    foreach ($case in $cases) {
        & $installed -u checks/m7/accept.py $base $release $case *> "$base/$case.log"
    }
    $tested=$clock.ElapsedMilliseconds
    & $installed checks/m7/review.py $base "$base-redacted" @required
    [ordered]@{prepareMs=$prepared;buildInstallAndComponentsMs=$built-$prepared;liveWithTeardownMs=$tested-$built;totalMs=$clock.ElapsedMilliseconds} |
        ConvertTo-Json | Set-Content -Encoding utf8 "$base-redacted/timing.json"
} finally {
    Pop-Location
    Write-Host "Check exit status, logs and PID ownership before removing the private directory $base"
}
