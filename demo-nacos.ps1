$DemoNacosFiles = @('bin/startup.cmd', 'bin/shutdown.cmd', 'target/nacos-server.jar', 'conf/nacos-logback.xml')

function Get-NacosListeners {
    [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() |
        Where-Object { $_.Port -in $DemoNacosPorts }
}

function Get-LiveNacosVersion {
    $state = (Invoke-DemoHttp 'http://127.0.0.1:8848/nacos/v3/admin/core/state').Content | ConvertFrom-Json
    if ($state.code -eq 0) { $state.data.version }
}

function Test-DemoNacos([string]$Version) {
    if (-not $Version) { $Version = Get-LiveNacosVersion }
    if ($Version -ne '3.1.0') {
        throw "Expected local Nacos 3.1.0. Detected version: $Version."
    }
    $registry = (Invoke-DemoHttp 'http://127.0.0.1:8848/nacos/v3/admin/ai/mcp/list?namespaceId=public&pageNo=1&pageSize=10').Content | ConvertFrom-Json
    $console = (Invoke-DemoHttp 'http://127.0.0.1:8083/v3/console/ai/mcp/list?namespaceId=public&pageNo=1&pageSize=10').Content | ConvertFrom-Json
    $registry.code -eq 0 -and $console.code -eq 0 -and @(Get-NacosListeners).Port -contains 9848
}

function Get-NacosReleaseHome([string]$Candidate) {
    if (-not $Candidate -or -not (Test-Path -LiteralPath $Candidate -PathType Container)) { return }
    foreach ($directory in $Candidate, (Join-Path $Candidate 'nacos')) {
        if ($DemoNacosFiles | Where-Object { -not (Test-Path -LiteralPath (Join-Path $directory $_) -PathType Leaf) }) { continue }
        try {
            $archive = [IO.Compression.ZipFile]::OpenRead((Join-Path $directory 'target/nacos-server.jar'))
            try {
                $metadata = $archive.GetEntry('META-INF/maven/com.alibaba.nacos/nacos-bootstrap/pom.properties')
                if (-not $metadata -or -not $archive.GetEntry('BOOT-INF/lib/nacos-core-3.1.0.jar')) { continue }
                $reader = [IO.StreamReader]::new($metadata.Open())
                try {
                    if ($reader.ReadToEnd() -match '(?m)^version=3\.1\.0\s*$') {
                        return (Resolve-Path -LiteralPath $directory).Path
                    }
                } finally { $reader.Dispose() }
            } finally { $archive.Dispose() }
        } catch [IO.InvalidDataException], [IO.IOException], [UnauthorizedAccessException] { continue }
    }
}

function Find-DemoNacosRelease {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $cacheRoot = Join-Path $DemoData 'nacos'
    $cache = Join-Path $cacheRoot 'nacos-server-3.1.0'
    $release = Get-NacosReleaseHome $env:NACOS_HOME
    if ($release) { Write-Host "Nacos 3.1.0 distribution (NACOS_HOME): $release"; return $release }
    if ($env:NACOS_HOME) { Write-Warning 'NACOS_HOME does not contain a valid Nacos 3.1.0 release. Checking other locations.' }
    $release = Get-NacosReleaseHome $cache
    if ($release) { Write-Host "Nacos 3.1.0 cached distribution: $release"; return $release }

    $locations = @($DemoRoot, (Join-Path $DemoRoot 'tools'), (Join-Path $env:USERPROFILE 'Downloads'),
        $env:USERPROFILE, $env:ProgramFiles, (Join-Path $env:LOCALAPPDATA 'Programs'))
    foreach ($drive in Get-PSDrive -PSProvider FileSystem) {
        if ($drive.Root -match '^[A-Za-z]:\\$') {
            $locations += @($drive.Root, (Join-Path $drive.Root 'tools'))
        }
    }
    $zip = $null
    foreach ($location in $locations | Select-Object -Unique) {
        foreach ($name in 'nacos-server-3.1.0', 'nacos-3.1.0', 'nacos') {
            $release = Get-NacosReleaseHome (Join-Path $location $name)
            if ($release) { Write-Host "Nacos 3.1.0 local distribution: $release"; return $release }
        }
        $candidateZip = Join-Path $location 'nacos-server-3.1.0.zip'
        if (-not $zip -and [IO.File]::Exists($candidateZip)) { $zip = $candidateZip }
    }
    $release = Get-NacosReleaseHome (Join-Path $DemoData 'nacos-3.1.0')
    if ($release) { Write-Host "Nacos 3.1.0 previously prepared runtime: $release"; return $release }

    [void][IO.Directory]::CreateDirectory($cacheRoot)
    $stage = Join-Path $cacheRoot ('.prepare-' + [guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($stage)
    try {
        $raw = Join-Path $stage 'distribution.zip'
        $extract = Join-Path $stage 'release'
        $localRelease = $null
        if ($zip) {
            Write-Host "Checking local Nacos archive: $zip"
            $localExtract = Join-Path $stage 'local-release'
            try {
                [IO.Compression.ZipFile]::ExtractToDirectory($zip, $localExtract)
                $localRelease = Get-NacosReleaseHome $localExtract
            } catch { Write-Warning "Cannot extract local Nacos archive: $($_.Exception.Message)" }
        }
        if ($localRelease) {
            $extract = $localExtract
        } else {
            if ($zip) { Write-Warning 'Local archive failed Nacos 3.1.0 validation. Downloading the official release.' }
            $url = 'https://download.nacos.io/nacos-server/nacos-server-3.1.0.zip'
            Write-Host "Downloading Nacos 3.1.0: $url"
            $curl = Get-Command curl.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($curl) {
                & $curl.Source --fail --location --silent --show-error --max-time 240 --output $raw $url
                if ($LASTEXITCODE -ne 0) { throw "Download failed (curl exit $LASTEXITCODE)." }
            } else {
                Invoke-WebRequest -Uri $url -OutFile $raw -UseBasicParsing -TimeoutSec 240
            }
            [IO.Compression.ZipFile]::ExtractToDirectory($raw, $extract)
        }
        if (-not (Get-NacosReleaseHome $extract)) { throw 'Archive does not contain the expected Nacos 3.1.0 Windows release.' }
        if ([IO.Directory]::Exists($cache)) {
            [IO.Directory]::Move($cache, "$cache.invalid-$([guid]::NewGuid().ToString('N'))")
        }
        [IO.Directory]::Move($extract, $cache)
        $release = Get-NacosReleaseHome $cache
        Write-Host "Nacos 3.1.0 prepared: $release"
        $release
    } catch {
        throw "Could not prepare Nacos 3.1.0. $($_.Exception.Message) Retry the startup or supply a valid release through NACOS_HOME."
    } finally {
        $absoluteStage = [IO.Path]::GetFullPath($stage)
        $absoluteCacheRoot = [IO.Path]::GetFullPath($cacheRoot)
        if ([IO.Path]::GetDirectoryName($absoluteStage) -eq $absoluteCacheRoot -and
            [IO.Path]::GetFileName($absoluteStage) -like '.prepare-*') {
            try { [IO.Directory]::Delete($absoluteStage, $true) }
            catch { Write-Warning "Could not remove preparation directory $absoluteStage." }
        }
    }
}

function Initialize-DemoNacos([string]$Source) {
    # The upstream script prompts for blank keys. Use an isolated configuration for this demo.
    $homePath = Join-Path $DemoData 'nacos-3.1.0'
    foreach ($file in $DemoNacosFiles) {
        $destination = Join-Path $homePath $file
        [void][IO.Directory]::CreateDirectory((Split-Path $destination -Parent))
        if ($Source -ne $homePath) { Copy-Item -LiteralPath (Join-Path $Source $file) -Destination $destination -Force }
    }
    $config = Join-Path $homePath 'conf/application.properties'
    if (-not [IO.File]::Exists($config)) {
        $secret = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes([guid]::NewGuid().ToString('N')))
        $identity = [guid]::NewGuid().ToString('N')
        [IO.File]::WriteAllLines($config, [string[]]@(
            'server.address=127.0.0.1', 'nacos.server.main.port=8848', 'nacos.console.port=8083',
            'nacos.core.auth.enabled=false', 'nacos.core.auth.admin.enabled=false', 'nacos.core.auth.console.enabled=false',
            'nacos.core.auth.server.identity.key=mercury-demo', "nacos.core.auth.server.identity.value=$identity",
            "nacos.core.auth.plugin.nacos.token.secret.key=$secret", 'db.pool.config.connectionTimeout=30000'
        ))
    }
    $homePath
}

function Find-DemoNacosProcess($Bootstrap, [string]$NacosHome) {
    $jar = (Join-Path $NacosHome 'target/nacos-server.jar').Replace('/', '\')
    $children = Get-CimInstance Win32_Process -Filter "ParentProcessId=$($Bootstrap.pid) AND Name='java.exe'"
    foreach ($child in $children) {
        if ($child.CommandLine -and $child.CommandLine.Replace('"', '').Replace('/', '\').IndexOf($jar, [StringComparison]::OrdinalIgnoreCase) -ge 0) {
            $process = Get-Process -Id $child.ProcessId -ErrorAction SilentlyContinue
            if ($process -and [long]$process.StartTime.ToUniversalTime().Ticks -ge [long]$Bootstrap.started) {
                return [pscustomobject]@{ pid = $process.Id; started = "$($process.StartTime.ToUniversalTime().Ticks)" }
            }
        }
    }
}

function Start-DemoNacos($State, [string]$Java) {
    if (@(Get-NacosListeners).Count) {
        try {
            if (-not (Test-DemoNacos)) { throw 'MCP Registry, console or gRPC is not ready.' }
        } catch { throw "Cannot reuse Nacos on 8848, 9848 and 8083. $($_.Exception.Message)" }
        $State.nacos.source = 'Reused'
        Save-DemoState $State
        Write-Host 'Ready: nacos (reused at 127.0.0.1:8848)'
        return
    }
    $javaHome = Split-Path (Split-Path $Java -Parent) -Parent
    if (-not (Test-Path -LiteralPath (Join-Path $javaHome 'bin/javac.exe'))) {
        throw 'Set JAVA_HOME to the Java 17 JDK directory before starting local Nacos.'
    }
    $null = Get-CimInstance Win32_Process -Filter "ProcessId=$PID"
    $State.nacos.home = Initialize-DemoNacos (Find-DemoNacosRelease)
    $State.nacos.source = 'Demo'
    Save-DemoState $State
    $bin = Join-Path $State.nacos.home 'bin'
    Start-DemoProcess $State 'nacos-bootstrap' $env:ComSpec @('/d', '/c', 'startup.cmd', '-m', 'standalone', '<NUL') $bin @{
        JAVA_HOME = $javaHome
        JAVA_TOOL_OPTIONS = ("$env:JAVA_TOOL_OPTIONS -Dnacos.remote.grpc.listen.ip=127.0.0.1").Trim()
    }
    $bootstrap = $State.processes | Where-Object name -eq 'nacos-bootstrap'
    $deadline = [DateTime]::UtcNow.AddSeconds(150)
    $lastError = 'Nacos has not opened its endpoints.'
    do {
        if (-not (Get-OwnedProcess $bootstrap)) { $lastError = 'startup.cmd exited.'; break }
        if (-not $State.nacos.process) {
            $State.nacos.process = Find-DemoNacosProcess $bootstrap $State.nacos.home
            if ($State.nacos.process) { Save-DemoState $State }
        }
        if ($State.nacos.process) {
            try {
                if (Test-DemoNacos) { Write-Host 'Ready: nacos (started at 127.0.0.1:8848)'; return }
            } catch { $lastError = $_.Exception.Message }
        }
        Start-Sleep -Milliseconds 600
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "Nacos startup failed: $lastError Logs: $($State.nacos.home)\logs and $($State.logs)\nacos-bootstrap.log."
}

function Stop-DemoNacos($State) {
    if ($State.nacos.source -ne 'Demo') { return }
    $bootstrap = $State.processes | Where-Object name -eq 'nacos-bootstrap'
    $javaEntry = $State.nacos.process
    if (-not $javaEntry -and $bootstrap -and (Get-OwnedProcess $bootstrap)) {
        $javaEntry = Find-DemoNacosProcess $bootstrap $State.nacos.home
    }
    # Official shutdown.cmd kills every JVM matching nacos.nacos. Stop only this run's verified PID.
    foreach ($entry in @($javaEntry, $bootstrap)) {
        if (-not $entry) { continue }
        $process = Get-OwnedProcess $entry
        if ($process) {
            Stop-Process -InputObject $process -Force
            if (-not $process.WaitForExit(10000)) { throw "Timed out stopping Nacos PID $($entry.pid)." }
        }
    }
}

function Show-DemoNacosStatus($State) {
    $listeners = @(Get-NacosListeners)
    $health = 'Stopped'
    $source = 'None'
    $version = '-'
    if ($listeners.Count) {
        $source = 'External'
        if ($State.nacos.source -eq 'Demo' -and $State.nacos.process -and (Get-OwnedProcess $State.nacos.process)) {
            $source = 'Demo'
        } elseif ($State.nacos.source -eq 'Reused') { $source = 'Reused' }
        $health = 'Unhealthy'
        try {
            $version = Get-LiveNacosVersion
            if (Test-DemoNacos $version) { $health = 'Healthy' }
        } catch { Write-Host "Nacos probe: $($_.Exception.Message)" }
    }
    $addresses = if ($listeners.Count) { ($listeners | ForEach-Object ToString) -join ', ' } else { '-' }
    Write-Host "Nacos: $health / version $version / owner $source / listeners $addresses"
    if ($State.nacos.home) { Write-Host "Nacos logs: $($State.nacos.home)\logs" }
}
