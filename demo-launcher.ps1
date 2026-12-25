$DemoRoot = $PSScriptRoot
$DemoData = Join-Path $DemoRoot '.demo-runtime'
$DemoStateFile = Join-Path $DemoData 'state.json'
$DemoNacosPorts = @(8848, 9848, 8083)
. "$PSScriptRoot/demo-nacos.ps1"
. "$PSScriptRoot/demo-tools.ps1"
$DemoServices = @('research-mcp-server', 'customer-mcp-server', 'admin-server',
    'mcp-gateway', 'entrance-gateway', 'admin-web')

function Use-DemoLock([scriptblock]$Action) {
    [void][IO.Directory]::CreateDirectory($DemoData)
    try {
        $lock = [IO.File]::Open((Join-Path $DemoData 'launcher.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
    } catch [IO.IOException] {
        throw 'Another Mercury Demo command is running. Retry after it finishes.'
    }
    try { & $Action } finally { $lock.Dispose() }
}

function Read-DemoState {
    if ([IO.File]::Exists($DemoStateFile)) {
        [IO.File]::ReadAllText($DemoStateFile) | ConvertFrom-Json
    }
}

function Save-DemoState($State) {
    $next = "$DemoStateFile.next"
    [IO.File]::WriteAllText($next, ($State | ConvertTo-Json -Depth 6))
    if ([IO.File]::Exists($DemoStateFile)) {
        [IO.File]::Replace($next, $DemoStateFile, "$DemoStateFile.backup")
        [IO.File]::Delete("$DemoStateFile.backup")
    } else {
        [IO.File]::Move($next, $DemoStateFile)
    }
}

function Get-OwnedProcess($Entry) {
    $process = Get-Process -Id $Entry.pid -ErrorAction SilentlyContinue
    if ($process -and -not $process.HasExited -and
        "$($process.StartTime.ToUniversalTime().Ticks)" -eq $Entry.started) { $process }
}

function Get-DemoSetting([string]$Name, [string]$DefaultValue) {
    $value = [Environment]::GetEnvironmentVariable($Name)
    if ([string]::IsNullOrWhiteSpace($value)) { return $DefaultValue }
    $value
}

function Get-DemoPort([string]$Name, [int]$DefaultPort) {
    $port = 0
    if (-not [int]::TryParse((Get-DemoSetting $Name "$DefaultPort"), [ref]$port) -or $port -lt 1 -or $port -gt 65535) {
        throw "$Name must be a TCP port number."
    }
    $port
}

function Get-DemoInputs([string[]]$Services) {
    $version = (Select-Xml -Path (Join-Path $DemoRoot 'pom.xml') -XPath '/*[local-name()="project"]/*[local-name()="version"]').Node.InnerText
    $jars = @{}
    $missing = @()
    foreach ($service in $Services | Where-Object { $_ -ne 'admin-web' }) {
        $jars[$service] = Join-Path $DemoRoot "$service/target/$service-$version.jar"
        if (-not (Test-Path -LiteralPath $jars[$service] -PathType Leaf)) { $missing += $service }
    }
    if ($missing.Count) {
        $maven = Find-DemoMaven
        Write-Host 'Building missing demo JARs...'
        Push-Location $DemoRoot
        try {
            & $maven -B -ntp -pl ($missing -join ',') -am -DskipTests package | Out-Host
            if ($LASTEXITCODE -ne 0) { throw "Maven package failed (exit $LASTEXITCODE)." }
        } finally { Pop-Location }
    }
    $web = Join-Path $DemoRoot 'admin-web'
    $vite = Join-Path $web 'node_modules/vite/bin/vite.js'
    $node = $null
    if ($Services -contains 'admin-web') {
        $node = (Get-Command node.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
        if (-not $node) {
            $node = Join-Path $env:ProgramFiles 'nodejs/node.exe'
        }
        if (-not [IO.File]::Exists($node)) { throw 'Admin Web requires Node.js. Install a supported Node.js version.' }
        $nodeVersion = [string](Get-DemoToolOutput $node @('--version'))
        $nodeRuntimeVersion = [version]($nodeVersion.TrimStart('v'))
        if ($nodeRuntimeVersion -lt [version]'20.19' -or
            ($nodeRuntimeVersion.Major -in 21,22 -and $nodeRuntimeVersion -lt [version]'22.12')) {
            throw "Admin Web requires Node.js 20.19+ or 22.12+. Found $nodeVersion."
        }
        if (-not (Test-Path -LiteralPath $vite -PathType Leaf)) {
            $npm = Join-Path (Split-Path $node -Parent) 'npm.cmd'
            if (-not [IO.File]::Exists($npm)) {
                $npm = (Get-Command npm.cmd -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
            }
            if (-not $npm) { throw 'Admin Web dependencies require npm to run npm ci.' }
            Write-Host 'Installing Admin Web dependencies...'
            Push-Location $web
            try {
                & $npm ci | Out-Host
                if ($LASTEXITCODE -ne 0) { throw "npm ci failed (exit $LASTEXITCODE)." }
            } finally { Pop-Location }
        }
    }
    @{ jars = $jars; node = $node; web = $web; vite = $vite }
}

function Start-DemoProcess($State, [string]$Name, [string]$Executable, [string[]]$Arguments,
        [string]$WorkingDirectory, [hashtable]$Variables) {
    $original = @{}
    try {
        # Explicitly scope inherited management credentials to the intended child.
        foreach ($variable in [Environment]::GetEnvironmentVariables().Keys) {
            if ($variable -match '^MERCURY_(ADMIN_TOKEN|ADMIN_PULL_KEY|CATALOG_KEY|AUDIT_KEY_FILE|INTERNAL_KEY|(?:RESEARCH|CUSTOMER)_(?:EDITOR|REVIEWER|READER)_TOKEN)$' -and
                -not $Variables.ContainsKey($variable) -and
                -not ($Name -eq 'admin-server' -and $variable -match '^MERCURY_(RESEARCH|CUSTOMER)_')) {
                $Variables[$variable] = $null
            }
        }
        foreach ($variable in $Variables.Keys) {
            $original[$variable] = [Environment]::GetEnvironmentVariable($variable)
            [Environment]::SetEnvironmentVariable($variable, $Variables[$variable])
        }
        $options = @{
            FilePath = $Executable; ArgumentList = $Arguments; WorkingDirectory = $WorkingDirectory
            WindowStyle = 'Hidden'; RedirectStandardOutput = Join-Path $State.logs "$Name.log"
            RedirectStandardError = Join-Path $State.logs "$Name.err.log"; PassThru = $true
        }
        $process = Start-Process @options
        try {
            $State.processes += [pscustomobject]@{
                name = $Name; pid = $process.Id; started = "$($process.StartTime.ToUniversalTime().Ticks)"
            }
            Save-DemoState $State
        } catch {
            if (-not $process.HasExited) { Stop-Process -InputObject $process -Force }
            throw
        }
    } finally {
        foreach ($variable in $original.Keys) {
            [Environment]::SetEnvironmentVariable($variable, $original[$variable])
        }
    }
}

function Save-AdminWebChildren($State) {
    $node = $State.processes | Where-Object name -eq 'admin-web'
    if (-not $node -or -not (Get-OwnedProcess $node)) { return }
    # Vite runs a persistent esbuild child from the project dependencies.
    foreach ($child in Get-CimInstance Win32_Process -Filter "ParentProcessId=$($node.pid) AND Name='esbuild.exe'") {
        $process = Get-Process -Id $child.ProcessId -ErrorAction SilentlyContinue
        if ($process -and [long]$process.StartTime.ToUniversalTime().Ticks -ge [long]$node.started) {
            $State.processes += [pscustomobject]@{
                name = 'admin-web-esbuild'; pid = $process.Id; started = "$($process.StartTime.ToUniversalTime().Ticks)"
            }
        }
    }
    Save-DemoState $State
}

function Invoke-DemoHttp([string]$Url, [hashtable]$Headers = @{}) {
    Invoke-WebRequest -Uri $Url -Headers $Headers -UseBasicParsing -TimeoutSec 3
}

function Test-DemoMcp([int]$Port, [string]$Token = '') {
    $url = "http://127.0.0.1:$Port/mcp"
    $headers = @{ Accept = 'application/json, text/event-stream' }
    if ($Token) { $headers.Authorization = "Bearer $Token" }
    $request = @{
        Uri = $url; Method = 'Post'; ContentType = 'application/json'; Headers = $headers
        Body = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"demo-readiness","version":"1"}}}'
        UseBasicParsing = $true; TimeoutSec = 3
    }
    $response = Invoke-WebRequest @request
    $session = @($response.Headers['Mcp-Session-Id'])[0]
    if (-not $session -or $response.Content -notmatch '"protocolVersion"\s*:\s*"2025-06-18"') { return $false }
    $headers['Mcp-Session-Id'] = $session
    $headers['MCP-Protocol-Version'] = '2025-06-18'
    $null = Invoke-WebRequest -Uri $url -Method Delete -Headers $headers -UseBasicParsing -TimeoutSec 3
    $true
}

function Test-DemoRegistration([string]$Server, [string]$Tool, [int]$Port) {
    $response = Invoke-DemoHttp "http://127.0.0.1:8083/v3/console/ai/mcp?namespaceId=public&mcpName=$Server"
    $entity = $response.Content | ConvertFrom-Json
    $endpoint = $entity.data.backendEndpoints | Where-Object {
        $_.address -eq '127.0.0.1' -and $_.port -eq $Port -and $_.path -eq '/mcp'
    } | Select-Object -First 1
    $entity.code -eq 0 -and $entity.data.name -eq $Server -and
        $entity.data.toolSpec.tools.name -contains $Tool -and $null -ne $endpoint
}

function Get-DemoCredentialFile([string]$FileName) {
    $directory = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'MercuryMcpDemo'
    [void][IO.Directory]::CreateDirectory($directory)
    $file = Join-Path $directory $FileName
    if (-not [IO.File]::Exists($file)) {
        $bytes = New-Object byte[] 32
        $random = [Security.Cryptography.RandomNumberGenerator]::Create()
        try { $random.GetBytes($bytes) } finally { $random.Dispose() }
        [IO.File]::WriteAllText($file, [Convert]::ToBase64String($bytes))
    }
    return $file
}

function Get-DemoCredential([string]$Name, [string]$FileName) {
    $value = Get-DemoSetting $Name ''
    if ($value) { return $value }
    [IO.File]::ReadAllText((Get-DemoCredentialFile $FileName))
}

function Get-GatewayStatus {
    $headers = @{
        'X-Mercury-Catalog-Key' = Get-DemoCredential 'MERCURY_CATALOG_KEY' 'catalog.key'
    }
    (Invoke-DemoHttp 'http://127.0.0.1:19000/admin/mcp/permission-status' $headers).Content | ConvertFrom-Json
}

function Test-DemoService($State, [string]$Name) {
    $headers = @{ Authorization = 'Bearer ' + (Get-DemoCredential 'MERCURY_ADMIN_TOKEN' 'admin.key') }
    switch ($Name) {
        'research-mcp-server' {
            (Test-DemoMcp $State.researchPort) -and (Test-DemoRegistration 'mercury-research' 'queryResult' $State.researchPort)
        }
        'customer-mcp-server' {
            (Test-DemoMcp $State.customerPort) -and (Test-DemoRegistration 'mercury-customer' 'queryCustomer' $State.customerPort)
        }
        'admin-server' { (Invoke-DemoHttp 'http://127.0.0.1:19090/api/admin/policy/versions' $headers).StatusCode -eq 200 }
        'mcp-gateway' {
            $status = Get-GatewayStatus
            $status.mode -eq $State.mode -and ($status.loadedVersion -gt 0 -or $status.syncResult -eq 'ADMIN_POLICY_NOT_PUBLISHED')
        }
        'entrance-gateway' { Test-DemoMcp 8080 'admin-token' }
        'admin-web' {
            (Invoke-DemoHttp 'http://127.0.0.1:5173/').StatusCode -eq 200 -and
                (Invoke-DemoHttp 'http://127.0.0.1:5173/api/admin/policy/versions' $headers).StatusCode -eq 200
        }
    }
}

function Wait-DemoService($State, [string]$Name) {
    $deadline = [DateTime]::UtcNow.AddSeconds(150)
    do {
        $entry = $State.processes | Where-Object name -eq $Name
        if (-not (Get-OwnedProcess $entry)) { throw "$Name exited. See $($State.logs)." }
        try {
            if (Test-DemoService $State $Name) { Write-Host "Ready: $Name"; return }
        } catch { }
        Start-Sleep -Milliseconds 600
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "$Name did not become ready. See $($State.logs)."
}

function Stop-MercuryDemo($State) {
    $errors = @()
    for ($index = $State.processes.Count - 1; $index -ge 0; $index--) {
        try {
            $entry = $State.processes[$index]
            if ($entry.name -eq 'nacos-bootstrap') { continue }
            $process = Get-OwnedProcess $entry
            if ($process) {
                Stop-Process -InputObject $process -Force
                if (-not $process.WaitForExit(10000)) { throw "Timed out stopping $($entry.name)." }
            }
        } catch { $errors += $_.Exception.Message }
    }
    try { Stop-DemoNacos $State } catch { $errors += $_.Exception.Message }
    if ($errors.Count) { throw ($errors -join ' ') }
    [IO.File]::Delete($DemoStateFile)
}

function Show-DemoStatus($State) {
    $mode = if ($State) { $State.mode } else { 'Not started' }
    Write-Host "Mode: $mode"
    if ($State.java) {
        Write-Host "Java: $($State.java.version) / $($State.java.executable)"
    } else {
        try {
            $jdk = Find-DemoJdk
            Write-Host "Java: $($jdk.version) / $($jdk.executable)"
        } catch { Write-Host "Java: unavailable. $($_.Exception.Message)" }
    }
    Show-DemoNacosStatus $State
    foreach ($name in $DemoServices) {
        $health = 'Not started'
        if ($State) {
            $entry = $State.processes | Where-Object name -eq $name
            if ($entry) {
                $health = 'Stopped'
                if (Get-OwnedProcess $entry) {
                    try { $health = if (Test-DemoService $State $name) { 'Healthy' } else { 'Unhealthy' } }
                    catch { $health = 'Unhealthy' }
                }
            }
        }
        Write-Host ("{0,-22} {1}" -f $name, $health)
    }
    $source = 'Unavailable'
    if (-not $State) { $source = 'Not started' }
    elseif ($gateway = $State.processes | Where-Object name -eq 'mcp-gateway') {
        if (Get-OwnedProcess $gateway) {
            try {
                $status = Get-GatewayStatus
                $provider = switch ($status.mode) {
                    'ADMIN' { 'AdminPermissionProvider' }
                    'XINGYUN' { 'LocalPermissionProvider' }
                    default { 'Unknown provider' }
                }
                $source = "$($status.mode) / $provider / version $($status.loadedVersion) / $($status.syncResult)"
            } catch { }
        }
    }
    Write-Host "Gateway source: $source"
    if ($State) { Write-Host "Logs: $($State.logs)" }
}

function Start-MercuryDemo([ValidateSet('ADMIN','XINGYUN')][string]$Mode) {
    Use-DemoLock {
        $existing = Read-DemoState
        if ($existing) {
            if ($existing.mode -ne $Mode) { throw "$($existing.mode) is already managed. Run .\stop-demo.ps1 before starting $Mode." }
            Write-Host "$Mode already has a managed run. Use .\stop-demo.ps1 to clear an incomplete or stopped run."
            Show-DemoStatus $existing
            return
        }

        $stamp = [DateTime]::Now.ToString('yyyyMMdd-HHmmss-fff')
        $state = [pscustomobject]@{
            mode = $Mode; processes = @()
            nacos = [pscustomobject]@{ source = 'None'; home = ''; process = $null }
            java = $null
            logs = Join-Path $DemoData "logs/$Mode/$stamp"
            researchPort = Get-DemoPort 'MERCURY_DEMO_RESEARCH_PORT' 8081
            customerPort = Get-DemoPort 'MERCURY_DEMO_CUSTOMER_PORT' 8082
        }
        $listeners = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port
        if ([string]::IsNullOrWhiteSpace($env:MERCURY_DEMO_CUSTOMER_PORT) -and $listeners -contains 8082 -and
            $listeners -notcontains 18082 -and $state.researchPort -ne 18082) {
            $state.customerPort = 18082
            Write-Host 'Customer port 8082 is in use. Using 18082 for this run.'
        }
        $ports = @(19000, 8080, $state.researchPort, $state.customerPort)
        $services = $DemoServices
        if ($Mode -eq 'ADMIN') { $ports += @(19090, 5173) }
        else { $services = @($DemoServices | Where-Object { $_ -notlike 'admin-*' }) }
        $allPorts = $ports + $DemoNacosPorts
        if (@($allPorts | Select-Object -Unique).Count -ne $allPorts.Count) { throw 'Demo ports must be distinct.' }
        $busy = @($ports | Where-Object { $listeners -contains $_ })
        if ($busy.Count) {
            throw "Ports already in use: $($busy -join ', '). For business ports use MERCURY_DEMO_RESEARCH_PORT or MERCURY_DEMO_CUSTOMER_PORT."
        }

        $state.java = Find-DemoJdk
        $auditFile = Get-DemoSetting 'MERCURY_AUDIT_KEY_FILE' ''
        if (-not $auditFile) { $auditFile = Get-DemoCredentialFile 'audit.key' }
        $internalKey = Get-DemoCredential 'MERCURY_INTERNAL_KEY' 'internal.key'
        $adminToken = Get-DemoCredential 'MERCURY_ADMIN_TOKEN' 'admin.key'
        $pullKey = Get-DemoCredential 'MERCURY_ADMIN_PULL_KEY' 'pull.key'
        if ($Mode -eq 'ADMIN' -and $adminToken -ceq $pullKey) { throw 'Admin token and pull key must be distinct.' }

        [void][IO.Directory]::CreateDirectory($state.logs)
        $originalJavaHome = [Environment]::GetEnvironmentVariable('JAVA_HOME')
        $originalPath = [Environment]::GetEnvironmentVariable('PATH')
        try {
            [Environment]::SetEnvironmentVariable('JAVA_HOME', $state.java.home)
            [Environment]::SetEnvironmentVariable('PATH', "$(Join-Path $state.java.home 'bin');$originalPath")
            Write-Host "Java: $($state.java.version) / $($state.java.executable)"
            $inputs = Get-DemoInputs $services
            Save-DemoState $state
            Start-DemoNacos $state $state.java.executable
            foreach ($service in $services) {
                $variables = @{}
                if ($service -eq 'admin-web') {
                    $variables.MERCURY_ADMIN_WEB_PROXY = 'http://127.0.0.1:19090'
                    $arguments = @(('"{0}"' -f $inputs.vite), '--host', '127.0.0.1', '--port', '5173', '--strictPort')
                    Start-DemoProcess $state $service $inputs.node $arguments $inputs.web $variables
                } else {
                    $arguments = @('-jar', ('"{0}"' -f $inputs.jars[$service]))
                    switch ($service) {
                        'research-mcp-server' {
                            $arguments += "--server.port=$($state.researchPort)"
                            $arguments += "--spring.ai.alibaba.mcp.nacos.register.port=$($state.researchPort)"
                        }
                        'customer-mcp-server' {
                            $arguments += "--server.port=$($state.customerPort)"
                            $arguments += "--spring.ai.alibaba.mcp.nacos.register.port=$($state.customerPort)"
                        }
                        'admin-server' {
                            $variables.MERCURY_INTERNAL_KEY = $internalKey
                            $variables.MERCURY_CATALOG_KEY = Get-DemoCredential 'MERCURY_CATALOG_KEY' 'catalog.key'
                            $variables.MERCURY_ADMIN_TOKEN = $adminToken
                            $variables.MERCURY_AUDIT_KEY_FILE = $auditFile
                            $variables.MERCURY_ADMIN_PULL_KEY = $pullKey
                            $variables.MERCURY_ADMIN_NACOS_URL = 'http://127.0.0.1:8848'
                            $variables.MERCURY_ADMIN_NACOS_NAMESPACE = 'public'
                            $variables.MERCURY_ADMIN_GATEWAY_URL = 'http://127.0.0.1:19000'
                        }
                        'mcp-gateway' {
                            $variables.MERCURY_INTERNAL_KEY = $internalKey
                            $variables.MERCURY_CATALOG_KEY = Get-DemoCredential 'MERCURY_CATALOG_KEY' 'catalog.key'
                            $variables.MERCURY_MCP_PERMISSION_MODE = $Mode
                            $variables.MERCURY_AUDIT_KEY_FILE = $auditFile
                            if ($Mode -eq 'ADMIN') {
                                $variables.MERCURY_ADMIN_URL = 'http://127.0.0.1:19090'
                                $variables.MERCURY_ADMIN_PULL_KEY = $pullKey
                            }
                        }
                        'entrance-gateway' { $variables.MERCURY_INTERNAL_KEY = $internalKey }
                    }
                    Start-DemoProcess $state $service $state.java.executable $arguments $DemoRoot $variables
                }
                Wait-DemoService $state $service
                if ($service -eq 'admin-web') { Save-AdminWebChildren $state }
            }
        } catch {
            $failure = $_
            try { Stop-MercuryDemo $state }
            catch { Write-Warning "Cleanup failed. Run .\stop-demo.ps1 again. $($_.Exception.Message)" }
            throw $failure
        } finally {
            [Environment]::SetEnvironmentVariable('JAVA_HOME', $originalJavaHome)
            [Environment]::SetEnvironmentVariable('PATH', $originalPath)
        }
        Write-Host "Mercury $Mode ready. MCP: http://127.0.0.1:8080/mcp"
        if ($Mode -eq 'ADMIN') { Write-Host 'Admin Web: http://127.0.0.1:5173/' }
        Write-Host "Logs: $($state.logs)"
    }
}
