# Requires PowerShell 7.4+, Java 17 and an existing local Nacos 3.1.0.
param([ValidateSet('LOCAL','ADMIN')][string]$Mode='LOCAL')
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot
$dir=Join-Path $root '.demo-runtime/platform'
New-Item -ItemType Directory -Force $dir | Out-Null
# Oracle javapath can spawn a second JVM. Track the real process.
$homeLine = & java.exe -XshowSettings:properties -version 2>&1 | Select-String '^\s*java.home\s*='
$java = Join-Path (($homeLine.ToString() -split '=',2)[1].Trim()) 'bin/java.exe'
if(!(Test-Path $java)){throw 'JDK 17 is required'}
$names=if($Mode -eq 'ADMIN'){'admin-server','mcp-gateway'}else{'mcp-gateway'}
foreach($name in $names){
    if(Test-Path "$dir/$name.json"){throw 'Check status.ps1 and stop.ps1 before starting a new platform.'}
    if(!(Test-Path "$root/$name/target/$name-0.1.0-SNAPSHOT.jar")){throw "Build $name first."}
}
$private=Join-Path $dir 'private.pem'
$public=Join-Path $dir 'public.pem'
if(!$env:MERCURY_GATEWAY_PRIVATE_KEY){
    if(!(Test-Path $private) -and !(Test-Path $public)){
        $rsa=[Security.Cryptography.RSA]::Create(2048)
        try{
            [IO.File]::WriteAllText($private,$rsa.ExportPkcs8PrivateKeyPem())
            [IO.File]::WriteAllText($public,$rsa.ExportSubjectPublicKeyInfoPem())
        }finally{$rsa.Dispose()}
    }
    if(!(Test-Path $private) -or !(Test-Path $public)){throw 'Incomplete signing key pair'}
    Write-Host "Demo public key for business servers: $public"
}else{$private=$env:MERCURY_GATEWAY_PRIVATE_KEY}
if($Mode -eq 'ADMIN' -and !$env:MERCURY_ADMIN_TOKEN){throw 'Set MERCURY_ADMIN_TOKEN in this shell.'}
$shared=@{}
if($Mode -eq 'ADMIN'){
    foreach($key in 'MERCURY_ADMIN_PULL_KEY','MERCURY_CATALOG_KEY'){
        $shared[$key]=[Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
    }
}
foreach($name in $names){
    $jar="$root/$name/target/$name-0.1.0-SNAPSHOT.jar"
    $vars=$shared.Clone()
    if($name -eq 'mcp-gateway'){
        $vars.MERCURY_ADMIN_TOKEN=$null
        $vars.MERCURY_GATEWAY_PRIVATE_KEY=$private
        $vars.MERCURY_MCP_PERMISSION_MODE=$Mode
    }else{$vars.MERCURY_GATEWAY_PRIVATE_KEY=$null}
    $child=Start-Process $java -ArgumentList @('-jar',('"'+$jar+'"')) -Environment $vars -PassThru `
        -WindowStyle Hidden -WorkingDirectory $root -RedirectStandardOutput "$dir/$name.log" `
        -RedirectStandardError "$dir/$name.err.log"
    @{id=$child.Id;started=$child.StartTime.ToFileTimeUtc().ToString();mode=$Mode} |
        ConvertTo-Json | Set-Content "$dir/$name.json"
    Write-Host "$name started (PID $($child.Id)), check logs in $dir for readiness."
}
