$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/demo-launcher.ps1"
Use-DemoLock {
    $state = Read-DemoState
    if ($state) { Stop-MercuryDemo $state }
    Write-Host 'Mercury Demo is stopped.'
}
