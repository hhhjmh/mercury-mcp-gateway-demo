param(
    [Parameter(Mandatory)][ValidateSet('start','stop','status')][string]$Action,
    [ValidateRange(1024,65535)][int]$Port=18084,
    [string]$Python=(Join-Path $PSScriptRoot '.demo-runtime/venv/Scripts/python.exe')
)
$ErrorActionPreference='Stop'
$runtime=Join-Path $PSScriptRoot '.demo-runtime'
[void][IO.Directory]::CreateDirectory($runtime)
$prefix=Join-Path $runtime "python-$Port"
$state="$prefix.json"
$proc=$null
if(Test-Path -LiteralPath $state){
    $saved=Get-Content -Raw -LiteralPath $state | ConvertFrom-Json
    $candidate=Get-Process -Id $saved.pid -ErrorAction SilentlyContinue
    if($candidate -and $candidate.StartTime.Ticks -eq $saved.started){ $proc=$candidate }
}
if($Action -eq 'status'){
    if($proc){ "Running PID=$($proc.Id) port=$Port" }else{ "Stopped port=$Port" }
    return
}
if($Action -eq 'stop'){
    if($proc){
        if([IO.Path]::GetDirectoryName($saved.stop) -ne $runtime -or
            [IO.Path]::GetFileName($saved.stop) -notmatch "^python-$Port-[a-f0-9]{32}\.stop$"){throw "Invalid state"}
        [IO.File]::WriteAllText($saved.stop,'stop')
        if(-not $proc.WaitForExit(20000)){ throw "Shutdown pending. Check $prefix.err" }
    }
    "Stopped port=$Port"
    return
}
if($proc){ throw "Already running PID=$($proc.Id)" }
if([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -contains $Port){
    throw "Port $Port in use"
}
$stop="$prefix-$([guid]::NewGuid().ToString('N')).stop"
$scriptPath=Join-Path $PSScriptRoot 'python-mcp-server-poc/src/server.py'
$proc=Start-Process -FilePath $Python -WindowStyle Hidden -PassThru -WorkingDirectory $PSScriptRoot `
    -ArgumentList @('-X','utf8','-u',('"'+$scriptPath+'"'),'--port',$Port,'--stop-file',('"'+$stop+'"')) `
    -RedirectStandardOutput "$prefix.log" -RedirectStandardError "$prefix.err"
@{pid=$proc.Id; started="$($proc.StartTime.Ticks)"; stop=$stop} | ConvertTo-Json | Set-Content -LiteralPath $state -Encoding UTF8
for($i=0; $i -lt 120; $i++){
    if($proc.HasExited){ throw "Server exited. Check $prefix.err" }
    if(Select-String -Path "$prefix.err" -SimpleMatch "registered mercury-python-demo port=$Port" -Quiet){
        "Registered PID=$($proc.Id) port=$Port"
        return
    }
    Start-Sleep -Milliseconds 500
}
throw "Registration pending. Check $prefix.err"
