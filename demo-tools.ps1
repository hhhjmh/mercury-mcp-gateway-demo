function Get-DemoToolOutput([string]$Executable, [string[]]$Arguments) {
    # Java prints version information on stderr even when the command succeeds.
    $ErrorActionPreference = 'Continue'
    $output = & $Executable @Arguments 2>&1
    if ($LASTEXITCODE -eq 0) { $output -join [Environment]::NewLine }
}

function Test-DemoJdk([string]$Directory) {
    if (-not $Directory) { return }
    $java = Join-Path $Directory 'bin/java.exe'
    $javac = Join-Path $Directory 'bin/javac.exe'
    if (-not [IO.File]::Exists($java) -or -not [IO.File]::Exists($javac)) { return }
    $version = [regex]::Match([string](Get-DemoToolOutput $java @('-version')), '(?m)^(?:openjdk|java) version "(17(?:[.+-][^"]*)?)"')
    if ($version.Success -and (Get-DemoToolOutput $javac @('-version')) -match '(?m)^javac 17(?:[.+-]\S*)?\s*$') {
        [pscustomobject]@{ home = (Resolve-Path -LiteralPath $Directory).Path
            executable = (Resolve-Path -LiteralPath $java).Path; version = $version.Groups[1].Value }
    }
}

function Find-DemoJdk {
    $jdk = Test-DemoJdk $env:JAVA_HOME
    if ($jdk) { return $jdk }

    foreach ($command in Get-Command javac.exe -All -CommandType Application -ErrorAction SilentlyContinue) {
        $jdk = Test-DemoJdk (Split-Path (Split-Path $command.Source -Parent) -Parent)
        if ($jdk) { return $jdk }
    }
    foreach ($command in Get-Command java.exe -All -CommandType Application -ErrorAction SilentlyContinue) {
        $settings = Get-DemoToolOutput $command.Source @('-XshowSettings:properties', '-version')
        if ($settings -match '(?m)^\s*java\.home\s*=\s*([^\r\n]+)') {
            $jdk = Test-DemoJdk $Matches[1].Trim()
            if ($jdk) { return $jdk }
        }
    }

    $registry = @('HKLM:\SOFTWARE\JavaSoft\JDK\17', 'HKLM:\SOFTWARE\JavaSoft\Java Development Kit\17',
        'HKLM:\SOFTWARE\WOW6432Node\JavaSoft\JDK\17', 'HKCU:\SOFTWARE\JavaSoft\JDK\17')
    foreach ($key in $registry) {
        $jdk = Test-DemoJdk (Get-ItemProperty -LiteralPath $key -Name JavaHome -ErrorAction SilentlyContinue).JavaHome
        if ($jdk) { return $jdk }
    }

    $programDirs = @($env:ProgramFiles, [Environment]::GetEnvironmentVariable('ProgramFiles(x86)'),
        (Join-Path $env:LOCALAPPDATA 'Programs')) | Where-Object { $_ }
    $candidates = @(Get-ChildItem -LiteralPath (Join-Path $env:USERPROFILE '.jdks') -Directory -ErrorAction SilentlyContinue)
    foreach ($base in $programDirs | Select-Object -Unique) {
        foreach ($vendor in 'Java', 'Eclipse Adoptium', 'Microsoft', 'Amazon Corretto') {
            $candidates += @(Get-ChildItem -LiteralPath (Join-Path $base $vendor) -Directory -ErrorAction SilentlyContinue)
        }
    }
    foreach ($directory in $candidates | Sort-Object Name -Descending) {
        $jdk = Test-DemoJdk $directory.FullName
        if ($jdk) { return $jdk }
    }
    throw 'A Java 17 JDK with both java.exe and javac.exe was not found. Install JDK 17 or point JAVA_HOME to an existing JDK 17.'
}

function Find-DemoMaven {
    $paths = @(Join-Path $DemoRoot 'mvnw.cmd')
    if ($env:MAVEN_HOME) { $paths += Join-Path $env:MAVEN_HOME 'bin/mvn.cmd' }
    $paths += (Get-Command mvn.cmd -CommandType Application -ErrorAction SilentlyContinue).Source
    foreach ($drive in Get-PSDrive -PSProvider FileSystem) {
        $ideRoot = Join-Path $drive.Root 'Program Files/JetBrains'
        foreach ($ide in Get-ChildItem -LiteralPath $ideRoot -Filter 'IntelliJ IDEA*' -Directory -ErrorAction SilentlyContinue |
                Sort-Object Name -Descending) {
            $paths += Join-Path $ide.FullName 'plugins/maven-plugin/lib/maven3/bin/mvn.cmd'
        }
    }
    foreach ($path in $paths) {
        if ($path -and [IO.File]::Exists($path)) { return $path }
    }
    throw 'Demo JARs need a build, but Maven was not found. Supply Maven, a Maven Wrapper, or an IntelliJ installation with bundled Maven.'
}
