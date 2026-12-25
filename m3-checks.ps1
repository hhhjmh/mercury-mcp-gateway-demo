# NOT_RUN until M7. -Live requires the isolated fixture documented in the Starter README.
param([switch]$Live)
$ErrorActionPreference = 'Stop'
$DemoRoot = $PSScriptRoot
. (Join-Path $DemoRoot 'demo-tools.ps1')
$jdk = Find-DemoJdk
$maven = Find-DemoMaven
$originalJava = $env:JAVA_HOME
$starter = 'mercury-mcp-server-spring-boot-starter'
$libs = Join-Path $DemoRoot ('.demo-runtime/m3-libs-' + [guid]::NewGuid().ToString('N'))
$extracted = [Collections.Generic.List[string]]::new()
Push-Location $DemoRoot
try {
    $env:JAVA_HOME = $jdk.home
    & $maven -B -ntp -DskipTests -pl $starter -am install
    if ($LASTEXITCODE) { throw 'Starter install failed' }
    & $maven -B -ntp -DskipTests -f examples/order-mcp-server/pom.xml package
    if ($LASTEXITCODE) { throw 'Independent build failed' }
    if ($Live) {
        & $maven -B -ntp -DskipTests -pl 'research-mcp-server,customer-mcp-server' -am package
        if ($LASTEXITCODE) { throw 'Demo build failed' }
    }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [void](New-Item -ItemType Directory -Path $libs)
    $jar = Join-Path $DemoRoot 'examples/order-mcp-server/target/order-mcp-server-1.0.0.jar'
    $zip = [IO.Compression.ZipFile]::OpenRead($jar)
    try {
        $paths = foreach ($entry in $zip.Entries) {
            if ($entry.FullName -match '^BOOT-INF/lib/[^/]+\.jar$') {
                $path = Join-Path $libs $entry.Name
                [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $path, $false)
                $extracted.Add($path)
                $path
            }
        }
    } finally { $zip.Dispose() }
    $cp = "$starter/target/test-classes;" + ($paths -join ';')
    $checks = @('M3Checks')
    if ($Live) { $checks += 'M3LiveChecks' }
    foreach ($check in $checks) {
        $timer = [Diagnostics.Stopwatch]::StartNew()
        & $jdk.executable '-XX:ActiveProcessorCount=2' '-Dfile.encoding=UTF-8' -cp $cp "demo.mercury.starter.$check" isolated
        $exitCode = $LASTEXITCODE
        Write-Output "$check exit=$exitCode elapsedMs=$($timer.ElapsedMilliseconds)"
        if ($exitCode) { throw "$check failed" }
    }
} finally {
    Pop-Location
    $env:JAVA_HOME = $originalJava
    # Only remove JARs created by this invocation, after all child JVMs have exited.
    foreach ($jarPath in $extracted) { [IO.File]::Delete($jarPath) }
    if ([IO.Directory]::Exists($libs)) { [IO.Directory]::Delete($libs) }
}
