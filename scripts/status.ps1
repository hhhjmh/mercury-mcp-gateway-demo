param([switch]$Stop)
$ErrorActionPreference='Stop'
$dir=Join-Path (Split-Path $PSScriptRoot) '.demo-runtime/platform'
foreach($name in 'mcp-gateway','admin-server'){
    $path="$dir/$name.json"
    if(!(Test-Path -LiteralPath $path)){Write-Host "$name not managed";continue}
    $record=Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
    $process=Get-Process -Id $record.id -ErrorAction SilentlyContinue
    if($process -and $process.ProcessName -eq 'java' -and $process.StartTime.ToFileTimeUtc().ToString() -eq $record.started){
        if(!$Stop){Write-Host "$name $($record.mode) running PID $($process.Id)";continue}
        Stop-Process -InputObject $process
        if(!$process.WaitForExit(10000)){throw "$name still running"}
    }
    if($Stop){Remove-Item -LiteralPath $path}
    Write-Host "$name stopped"
}
