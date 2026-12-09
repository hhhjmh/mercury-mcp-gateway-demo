$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/demo-launcher.ps1"
Use-DemoLock { Show-DemoStatus (Read-DemoState) }
