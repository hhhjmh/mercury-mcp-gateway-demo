# Windows only. Run from a clean Git worktree, using a new, short absolute Work path.
param([Parameter(Mandatory)][string]$Work,[Parameter(Mandatory)][string]$NacosHome,
    [Parameter(Mandatory)][string]$Repository,[Parameter(Mandatory)][string]$Wheels,
    [Parameter(Mandatory)][string]$Ui,[Parameter(Mandatory)][string]$Chrome,[string]$BuildSettings,[switch]$Resume)
$ErrorActionPreference='Stop'
$PSNativeCommandUseErrorActionPreference=$true
$src=(Resolve-Path "$PSScriptRoot/../..").Path
Set-Location $src
if (!$IsWindows -or !$env:JAVA_HOME -or (git status --porcelain) -or $env:PYTHONOPTIMIZE) {throw "Need clean Windows checkout, JDK, assertions"}
$sha=git rev-parse HEAD
$python=(Get-Command python.exe).Source
$mvn=(Get-Command mvn.cmd).Source
$cleanArgs=@('-B','-ntp','-DskipTests','-o')
if ($BuildSettings) {$cleanArgs+='-s',(Resolve-Path $BuildSettings).Path}
$n=(Resolve-Path $NacosHome).Path
$env:M7_NACOS_DIST=$n
$env:M7_BROWSER=(Resolve-Path $Chrome).Path
$env:PYTHONUTF8='1'
$env:PIP_NO_INDEX='1'
$env:PIP_FIND_LINKS=(Resolve-Path $Wheels).Path
$env:PIP_DISABLE_PIP_VERSION_CHECK='1'
$env:npm_config_offline='true'
$env:MAVEN_OPTS='-Dfile.encoding=UTF-8'
$b=[IO.Path]::GetFullPath($Work)
$s="$b/s"
$env:MAVEN_ARGS="-o -Dmaven.repo.local=$b/repo"
if (!$Resume) {
    if (Test-Path -LiteralPath $b) {throw "Need new work directory"}
    New-Item -Type Directory $b,$s,"$b/repo","$b/tmp","$b/D","$b/F","$b/B","$b/C","$b/schema"|Out-Null
    $sha|Set-Content "$b/sha"
    git ls-tree -r HEAD |Set-Content "$b/tree.txt"
    git archive HEAD -o "$b/input.zip"
    tar -xf "$b/input.zip" -C $s
    Get-ChildItem -LiteralPath $Repository|Where-Object Name -ne "demo"|Copy-Item -Recurse -Destination "$b/repo"
    git show fc8c269:admin-server/src/main/resources/schema.sql|Set-Content "$b/schema/control.sql"
    git show fc8c269:mcp-gateway/src/main/resources/gateway-audit.sql|Set-Content "$b/schema/calls.sql"
    git show 27b751d:admin-server/src/main/resources/schema.sql|Set-Content "$b/schema/legacy.sql"
}
if ((Get-Content "$b/sha") -ne $sha) {throw "Different inputs"}
$env:TMP=$env:TEMP="$b/tmp"
$script:failed=@()
function Invoke-MercuryStep([string]$name,[string]$exe,[string[]]$argv,[switch]$Continue,[switch]$ExpectFailure) {
    if ($sha -ne (git -C $src rev-parse HEAD)) {throw "Candidate moved"}
    $log="$b/$name.log"
    if (Test-Path "$log.rc") {
        if (!$Resume) {throw "Repeated step $name"}
        if ((Get-Content "$log.rc") -eq '0') {return}
        throw "Review prior failure $name"
    }
    if (Test-Path $log) {throw "Inspect interrupted step $name"}
    $start=Get-Date
    $run=[ordered]@{name=$name;sha=$sha;started=$start.ToString("o");exe=(Split-Path $exe -Leaf);argv=$argv}
    $run|ConvertTo-Json -Compress|Add-Content "$b/start.jsonl"
    Write-Output "START $name $start"
    $PSNativeCommandUseErrorActionPreference=$false
    & $exe @argv *> $log
    $exitCode=$LASTEXITCODE
    $ok=if($ExpectFailure){$exitCode -ne 0}else{$exitCode -eq 0}
    $run.end=(Get-Date).ToString("o")
    $run.rc=$exitCode
    $run.negative=[bool]$ExpectFailure
    $run|ConvertTo-Json -Compress|Add-Content "$b/end.jsonl"
    [int](!$ok)|Set-Content "$log.rc"
    Write-Output "END $name rc=$exitCode"
    if (!$ok) {
        $script:failed+=$name
        if (!$Continue) {throw "$name exited $exitCode"}
    }
}
Set-Location $s
Invoke-MercuryStep package $mvn ($cleanArgs+@('clean','package'))
Invoke-MercuryStep install $mvn @('-B','-ntp','-DskipTests','install','-am','-pl','mercury-mcp-server-spring-boot-starter')
Invoke-MercuryStep order $mvn ($cleanArgs+@('-f','examples/order-mcp-server/pom.xml','clean','package'))
Invoke-MercuryStep node npm.cmd @('--prefix','admin-web','ci','--no-audit','--no-fund')
Invoke-MercuryStep ui npm.cmd @('--prefix','admin-web','run','build')
$ps=@('-NoProfile','-File')
foreach ($pass in 'component','reverse') {
    $ids=if ($pass -eq 'component') {1,2,3,5,6} else {6,5,3,2,1}
    foreach ($id in $ids) {
        $params=if($id -eq 2){'./m1-checks.ps1','-M2'}else{"./m$id-checks.ps1"}
        Invoke-MercuryStep "$pass$id" pwsh ($ps+$params) -Continue
    }
    Invoke-MercuryStep $(if($pass -eq 'component'){'wheels'}else{'wheels2'}) pwsh ($ps+@('./m4-checks.ps1','-Python',$python))
}
# Negative control uses an empty checkout fragment, never removes an existing binary.
$bad="$b/negative"
if (!(Test-Path $bad)) {
    New-Item -Type Directory $bad|Out-Null
    Copy-Item m1-checks.ps1,demo-tools.ps1 $bad
}
Invoke-MercuryStep missingJar pwsh ($ps+"$bad/m1-checks.ps1") -ExpectFailure
if (!(Select-String -Quiet 'Run mvn package first' "$b/missingJar.log")) {throw 'unexpected control'}
Invoke-MercuryStep invalidM4 pwsh ($ps+@('./m4-checks.ps1','-Outage')) -ExpectFailure
if (!(Select-String -Quiet 'Use -Live -Outage' "$b/invalidM4.log")) {throw 'unexpected control'}
Invoke-MercuryStep fix-build $mvn @('-B','-ntp','-DskipTests','-pl','mcp-gateway','-am','package')
Invoke-MercuryStep fix-check pwsh ($ps+'./m6-checks.ps1') -Continue
$py=(Get-ChildItem .demo-runtime/m4-*/installed/Scripts/python.exe|Sort-Object FullName|Select-Object -First 1).FullName
$paths=@('*/target/*.jar','examples/*/target/*.jar','.demo-runtime/m4-*/dist/*','admin-web/dist/assets/*','admin-web/dist/index.html')
Get-ChildItem -Path $paths -File|Get-FileHash|Select-Object Hash,@{n='name';e={$_.Path.Substring($s.Length+1)}}|ConvertTo-Json|Set-Content "$b/artifacts.json"
foreach($part in 'b','c') {
    $params=$ps+@("$src/m7-$part-checks.ps1",'-NacosHome',$n,'-Python',$python,'-Work',"$b/$part",'-OfflineRepository',$Repository)
    if($part -eq 'c'){$params+='-Group','all'}
    Invoke-MercuryStep "outer-$part" pwsh $params -Continue
    if ($part -eq 'b') {
        $run=(Get-ChildItem "$b/B/b-????????" -Directory).FullName
        if ($run) {Invoke-MercuryStep b-review $py @('checks/m7/evidence.py',$run,"$b/B/export") -Continue}
    }
}
$env:PYTHONPATH=$Ui
foreach($group in 'legacy','api','desk','guard','roles','window','ux'){
    $dir=if($group -eq 'ux'){"$b/F"}else{"$b/D"}
    Invoke-MercuryStep "d-$group" $py @('-u','checks/m7/admin_d.py',$dir,$n,$group,$sha) -Continue
}
Invoke-MercuryStep d-review $py @('checks/m7/d_review.py',"$b/D","$b/D/export") -Continue
foreach($group in 'm5 m6 transfer aj ap xj xp ajfault apfault xjfault xpfault api adual xdual storage stall migrate xmigrate pages outage'.Split(' ')){
    Invoke-MercuryStep "e-$group" $py @('-u','checks/m7/e_run.py',$b,$n,$group,$sha,$sha) -Continue
    Invoke-MercuryStep "read-$group" $py @('-u','checks/m7/e_read.py',$b) -Continue
}
foreach($tag in 'journal1','journal2','journalF') {
    $j="$b/$tag"
    $class=if($tag -eq 'journalF'){'JournalF'}else{'JournalE'}
    if(!(Test-Path -LiteralPath $j)) {
        New-Item -ItemType Directory $j|Out-Null
        Copy-Item "checks/m7/$class.java" $j
        $zip=[IO.Compression.ZipFile]::OpenRead((Get-ChildItem "$s/mcp-gateway/target/*.jar").FullName)
        try {
            foreach($item in $zip.Entries) {
                if ($item.FullName -like 'BOOT-INF/lib/*.jar') {
                    [IO.Compression.ZipFileExtensions]::ExtractToFile($item,"$j/"+$item.Name)
                }
            }
        } finally {$zip.Dispose()}
    }
    Push-Location $j
    try {
        $cp="$j;$s/mcp-gateway/target/classes;$j/*"
        Invoke-MercuryStep "$tag/compile" javac @('-encoding','UTF-8','-cp',$cp,'-d','.',"$class.java")
        Invoke-MercuryStep "$tag/writer" java @('-Xmx512m','-XX:ActiveProcessorCount=2','-XX:TieredStopAtLevel=1','-cp',$cp,"demo.mercury.gateway.$class") -Continue
    } finally {Pop-Location}
}
Invoke-MercuryStep e-review $py @('checks/m7/e_review.py',$b,"$b/redacted") -Continue
foreach($group in 'xroute','aroute','stop','apolicy','xpolicy','history','aload','xload','ateam','xteam') {
    Invoke-MercuryStep "f-$group" $py @('-u','checks/m7/f_run.py',"$b/F",$n,$group,$sha) -Continue
}
if ($script:failed.Count) {throw ("Failed steps: "+($script:failed -join ','))}
