param([switch]$Live, [switch]$M2, [switch]$M2Live, [switch]$M5, [switch]$M6)
$ErrorActionPreference='Stop'
$DemoRoot=$PSScriptRoot
. (Join-Path $DemoRoot 'demo-tools.ps1')
$jdk=Find-DemoJdk
$libs = Join-Path $DemoRoot ('.demo-runtime/check-libs-' + [guid]::NewGuid().ToString('N'))
$extracted = [Collections.Generic.List[string]]::new()
Push-Location $DemoRoot
try {
    $gateway='mcp-gateway/target/mcp-gateway-0.1.0-SNAPSHOT.jar'
    $admin='admin-server/target/admin-server-0.1.0-SNAPSHOT.jar'
    if(!(Test-Path $gateway) -or !(Test-Path $admin)){throw 'Run mvn package first'}
    # Use only this build's runtime dependencies, including the reactor permission-model.
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [void](New-Item -ItemType Directory -Path $libs)
    $zip=[IO.Compression.ZipFile]::OpenRead((Resolve-Path $gateway).Path)
    try {
        $paths=foreach($entry in $zip.Entries){
            if($entry.FullName -match '^BOOT-INF/lib/[^/]+\.jar$'){
                $path=Join-Path $libs $entry.Name
                [IO.Compression.ZipFileExtensions]::ExtractToFile($entry,$path,$false)
                $extracted.Add($path)
                $path
            }
        }
    }finally{ $zip.Dispose() }
    $cp='mcp-gateway/target/test-classes;mcp-gateway/target/classes;'+($paths -join ';')
    $checks=@('PhaseOneChecks','PhaseTwoChecks','M1Checks')
    if($M2 -or $M2Live){ $checks=@('M2Checks') }
    if($M5){ $checks=@('ForwardingChecks','M5Checks','M2Checks','PhaseOneChecks','PhaseTwoChecks') }
    if($M6){ $checks=@('M1Checks','PhaseTwoChecks','M6Checks') }
    if($M2Live){ $checks+='M2LiveChecks' }
    foreach($check in $checks){
        if($check -eq 'M2LiveChecks'){ $extra=@('isolated-admin') }else{ $extra=@() }
        if($check -eq 'PhaseTwoChecks'){ $extra=@($admin) }
        if($check -eq 'M1Checks' -and $Live){ $extra=@('live') }
        $timer = [Diagnostics.Stopwatch]::StartNew()
        & $jdk.executable '-XX:ActiveProcessorCount=2' '-Dfile.encoding=UTF-8' -cp $cp "demo.mercury.gateway.$check" @extra
        $exitCode = $LASTEXITCODE
        Write-Output "$check exit=$exitCode elapsedMs=$($timer.ElapsedMilliseconds)"
        if($exitCode){throw "$check failed"}
    }
} finally {
    Pop-Location
    # Only remove JARs created by this invocation, after all child JVMs have exited.
    foreach ($jarPath in $extracted) { [IO.File]::Delete($jarPath) }
    if ([IO.Directory]::Exists($libs)) { [IO.Directory]::Delete($libs) }
}
