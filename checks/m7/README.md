# M7-B 本机复演

在一次性 Windows 测试机执行。请使用 PowerShell 7.4+、JDK 17（JAVA_HOME）、Maven 3.9、CPython 3.10 和解压的 Nacos 3.1.0。Maven、Python 和 Git 需在 PATH 中。保留历史提交 fe108e6 供 legacy 单独导出。脚本只使用当前提交的归档，请先确认 HEAD。需要能下载公开依赖，或提供与 A 一致的离线第三方 Maven 仓库和 pip wheelhouse。不要放入旧业务制品。

```powershell
# 在独立 pwsh 会话运行。使用短、无空格路径作为工作根目录。
$env:PIP_NO_INDEX = '1'
$env:PIP_FIND_LINKS = 'D:\deps\wheels'
./m7-b-checks.ps1 -NacosHome D:\deps\nacos-3.1.0 -Work D:\lab -OfflineRepository D:\deps\repository
# 单独复测（联网取依赖时省略离线选项并使用新会话）
./m7-b-checks.ps1 -NacosHome D:\deps\nacos-3.1.0 -Work D:\lab -Group java,python
```

统一驱动从源码构建两端及官方 SDK 测试客户端。自动化依赖不代表业务依赖。Java 团队只需独立 Maven 工程、Java Starter 和 JDK，构建后只部署 JAR。Python 团队安装 Python Starter 和业务 Wheel，直接从虚拟环境启动。两者均需要网络可达的专用 Nacos、入口、网关、Admin、正确的命名空间和版本、网关公钥、资产审核及生效授权。注册不代表发布。测试中的 18090 只用于隔离的本机模拟。

| Group | 内容 |
|---|---|
| m3、java | 原 M3 Live，独立订单和新 BatchTools 服务 |
| python | 独立订单和新 batch.py 服务 |
| m1 | 两个 Java 服务在线时加入 Python POC，三轮原脚本和业务日志核对 |
| m4、outage | 分别启动 Java 订单和模拟实例，交由 M4 脚本管理 Python 实例。前者追加两种官方客户端，后者根据两条提示停止、重启同目录注册中心 |
| life、missing | 双实例、异常退出、重启、注册中心中断及保留或丢失定义 |
| sdk、legacy、updates | 并发创建和关闭，归档比较和显式迁移，真实技术定义增删及冲突 |
| routes | 两种服务的受控混合池、初始化变更与已执行后断连 |
| m2、matrix | M2 Live 和隔离 ADMIN 双端权限矩阵 |

禁止同机并发跑组。端口范围见 host.PORTS。脚本需读写自身运行目录、枚举 TCP 及进程、对本轮 JVM 使用本地 Attach。Nacos 为无认证单机测试实例，网络必须隔离，尤其要限制 7848。不要用于共享服务器。启动前清除外部环境注入，禁止使用生产凭据。故障操作只针对本轮创建的进程和定义。Nacos 停止使用进程终止并单列，业务正常退出必须返回零。M1 若停在 PASS，保留线程栈和进程现场排查。

新建目录包含私密临时数据，禁止整体上传。结束后用本轮 installed 虚拟环境执行 `python checks/m7/evidence.py <运行根目录> <空输出目录>`。仅导出 events.jsonl 结构化记录，复查敏感字段。无 done、非零退出或残留进程均需排查。保留首次失败，在全新目录用 -Group 复测。确认事件中所有 PID、端口已释放及真实路径属于本轮，完成脱敏复核后仅删除本轮一次性目录。异常中断时先核对进程创建时间、目录、归属标识，严禁按进程名批量清理。

## M7-C 身份、权限及双模式

在隔离 Windows 上使用与 B 相同的 JDK、Maven、Python、Nacos 发行目录，另需 Node 22.12+、npm 和本机 Attach。仅在干净的 pwsh 7 进程运行，禁用 Python 优化。预留 host.PORTS 和 5173，不并行运行。离线时设置上文的 pip 变量，并预填 npm 缓存。提供的 Maven 仓库只取第三方依赖。入口导出当前 HEAD，确保已提交待验收文件。所有运行目录及命令行输出仅供本机核查。

```powershell
./m7-c-checks.ps1 -NacosHome D:\deps\nacos-3.1.0 -Work D:\lab -OfflineRepository D:\deps\repository
# 指定分组，使用单独一次性进程。联网取依赖时可省略离线选项
./m7-c-checks.ps1 -NacosHome D:\deps\nacos-3.1.0 -Work D:\lab -Group identity,dual
```

| 分组 | 实际路径 |
|---|---|
| m5 | 先组件，再用已安装 Wheel 的解释器运行 m5-checks -Live。独立无注册直连夹具、双模式订单、在途及超时 |
| identity | 仅测试类路径编译 SyntheticSource 和 ContextProbe，Python 独立运行 context_probe.py。并发用户、纯应用、签名、目录和四维主体隔离 |
| dual | 分别运行 adual、xdual，自动比较共同条件。可单独选择其中一个以复测权限、会话和来源恢复 |
| ajava、apython、xjava、xpython | 每组单独 Nacos，两轮完整平台和独立订单。a 代表 ADMIN，x 代表 XINGYUN |
| launcher | 仅在一次性归档启动默认的两种脚本，使用本组预启动 Nacos。原脚本固定双 Java 示例，单语言证明见上行 |
| all | 全部组。review.py 复核末次状态、必需行为、日志扫描、两模式矩阵和部署对比 |

复验可使用同样的干净归档按下列细分步骤执行。先按根 README 执行 Maven package、m5-checks 组件、Starter install 和订单 POM package。执行 m4-checks.ps1 构建及安装独立 Wheel，在 admin-web 目录执行 npm ci。不要在 Live 期间重编译或改写运行副本。保证当前目录为新建运行根下的 s，且没有旧状态文件、数据库或业务数据。

```powershell
$base = Split-Path $PWD.Path
$python = (Get-ChildItem .demo-runtime/m4-*/installed/Scripts/python.exe).FullName
$env:TMP = "$base/tmp"
$env:TEMP = $env:TMP
$env:PYTHONUTF8 = '1'
& $python -u checks/m7/accept.py $base D:\deps\nacos-3.1.0 m5
# 依次选择 identity、adual、xdual、ajava、apython、xjava、xpython、launcher
# 每次检查 $LASTEXITCODE，失败后保存现场并检查端口，独立组可继续
& $python checks/m7/review.py $base "$base-redacted" all
```

末尾可以用本次实际选择的分组替代 all，dual 需写 adual xdual。导出目录必须不存在。每次重跑保留独立 events.jsonl。脚本失败时不将历史成功当作本次结果。仅发布经复核的导出目录，另存首次失败摘要。每组由 Lab.close 清理受管进程和密钥，Windows 脚本按状态文件停机。异常时先核对专用目录、标记、PID 与创建时间。确认无残留进程、端口及文件占用后仅清理本次一次性根目录。禁止把未脱敏目录纳入版本控制。

## M7-D 管理台与双库对账

Windows、PowerShell 7、JDK 17、Maven 3.9、Python 3.10、Node 22 和 npm 10。配置 JAVA_HOME、PATH。下例从已提交工作树启动，使用短路径本地全新副本，环境变量 M7_NACOS_DIST 指向本机未改动的 Nacos 3.1.0 发行目录，M7_BROWSER 指向 Chrome 可执行文件。实测 Chrome 159.0.8154.112，官方 MCP Python 1.30.0，Playwright 1.55.0 仅装入外置 ui。不要传个人浏览器配置、已用 Nacos 数据、外部管理地址或真实凭据。宿主须隔离外部访问，特别是 7848。

```powershell
$ErrorActionPreference='Stop'
$PSNativeCommandUseErrorActionPreference=$true
$sha=git rev-parse HEAD
$root=$PWD.Path
$b=Join-Path (Split-Path $root) ('d7-'+[guid]::NewGuid().ToString('N').Substring(0,6))
if(Test-Path -LiteralPath $b){throw 'Use a new directory'}
New-Item -ItemType Directory $b,"$b/s","$b/tmp","$b/repo" | Out-Null
$env:TMP=$env:TEMP="$b/tmp"
$env:PYTHONUTF8='1'
git archive HEAD -o "$b/source.zip"
tar -xf "$b/source.zip" -C "$b/s"
Set-Location "$b/s"
$env:MAVEN_ARGS="-Dmaven.repo.local=$b/repo"
$env:MAVEN_OPTS='-Dfile.encoding=UTF-8'
mvn.cmd -B -ntp -DskipTests package
pwsh -NoProfile -File ./m6-checks.ps1
mvn.cmd -B -ntp -DskipTests install -am -pl mercury-mcp-server-spring-boot-starter
mvn.cmd -B -ntp -DskipTests -f examples/order-mcp-server/pom.xml package
npm.cmd --prefix admin-web ci --no-audit --no-fund
npm.cmd --prefix admin-web run build
pwsh -NoProfile -File ./m4-checks.ps1 -Python python.exe
$python=(Get-ChildItem .demo-runtime/m4-*/installed/Scripts/python.exe).FullName
python.exe -m pip install --target "$b/ui" playwright==1.55.0
$env:PYTHONPATH="$b/ui"
foreach($group in 'legacy','api','desk','guard','roles','window'){
  & $python -u checks/m7/admin_d.py $b $env:M7_NACOS_DIST $group $sha
  if($LASTEXITCODE){throw "Failed $group"}
}
pwsh -NoProfile -File ./m1-checks.ps1 -M2
& $python checks/m7/d_review.py $b "$b-redacted"
Set-Location $root
```

实测逐组运行，非外层一键脚本。使用已缓存依赖时，先将 Maven 缓存中除 demo 外的依赖复制到空 repo，MAVEN_ARGS 加 -o。npm 可设 npm_config_offline=true。M4 可设 PIP_NO_INDEX=1 并用 PIP_FIND_LINKS 指向已备齐的 wheel 目录，安装独立 Playwright 时另备其依赖或恢复正常 pip 源。确保没有 PYTHONOPTIMIZE。运行前核对 host.PORTS 加 5173、18105、18106 均空闲。每组独立生成密钥、目录、空白 Nacos 和 H2。legacy 启动独立 Nacos 后设置 MERCURY_M6_LIVE=isolated 并执行 m6-checks.ps1 -Live -Python。该入口的 browser NOT_RUN 不代表独立 Chrome 组结果。

- api 运行凭据矩阵、真实并发、混合实例和转移门禁。window 验证 Python 时间窗和重启。
- desk 使用 Vite preview 运行构建产物，执行五页、原会话、双语言与分页。guard 通过 18105 本地代理延迟真实响应和注入指定状态，另有真实停服。roles 测多窗口和部门权限，额外 Chrome 使用新目录及私有管道验证原生标签切换。
- 每组保留 events.jsonl，成功组有只读副本白名单 audit.json。d_review.py 要求最新六组均成功，按 traceId、请求、阶段、审批与版本核对并导出至不存在的新目录。保留失败过程，每组只导出最新完整截图和双库。首次失败另补原因、修复提交及复测，输出需人工复核再提交。
- 每组 finally 回收受管服务。出错先按事件中的 PID、创建时间、命令行和专用目录核对归属，禁止全局停 Java、Node 或 Chrome。确认无监听、无所属进程、所有 mv.db 可独占打开、无重解析点，核实绝对路径与本人创建的空白根一致后仅删除本次临时副本。原日志和密钥不得入库。

## M7-E 故障、迁移与审计

以下是 Windows PowerShell 7 分组复演方式。仅在本人创建的独立空目录中执行，关闭自动重试。记录产品和驱动的完整 SHA，使用 JDK 17、Maven 3.9、Python 3.10、现有离线仓库和 M4 锁定的 Wheel。用本地 Nacos 3.1.0 分发目录作为只读输入。预先确认 7848、8080–8083、8848、9848、9849、18084–18090、18101–18110、19000、19090 无占用，业务和管理接口只用回环。LoopbackProvider 仅在独立 Nacos 进程使用，运行后核对 PID 与全部监听地址。保持断言开启，不附着已有 Nacos。

在干净开发工作树设置 `$b` 为不存在的本轮绝对目录。以下用当前提交重新构建，历史多提交执行顺序见报告。所有原生命令都须检查退出码。失败后先保留输出、核实进程和端口，定位原因后才在新 runId 中复测。不要将原始目录交付。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$src = $PWD.Path
if (!$b -or (Test-Path -LiteralPath $b) -or (git status --porcelain)) {throw 'need a new lab and clean source'}
$sha = git rev-parse HEAD
$n = "$src/.demo-runtime/nacos-3.1.0"
$s = "$b/s"
New-Item -ItemType Directory $b,$s,"$b/tmp","$b/repo","$b/schema" | Out-Null
$env:TMP = $env:TEMP = "$b/tmp"
$env:PYTHONUTF8 = '1'
$env:MAVEN_ARGS = "-o -Dmaven.repo.local=$b/repo"
$env:MAVEN_OPTS = '-Dfile.encoding=UTF-8'
$env:PIP_NO_INDEX = '1'
$env:PIP_FIND_LINKS = "$src/.demo-runtime/m4/wheels"
$env:PIP_DISABLE_PIP_VERSION_CHECK = '1'
git archive HEAD -o "$b/source.zip"
tar -xf "$b/source.zip" -C $s
Get-ChildItem "$src/.demo-runtime/repository" | Where-Object Name -ne 'demo' | Copy-Item -Recurse -Destination "$b/repo"
git show fc8c269:admin-server/src/main/resources/schema.sql | Set-Content "$b/schema/control.sql" -Encoding utf8
git show fc8c269:mcp-gateway/src/main/resources/gateway-audit.sql | Set-Content "$b/schema/calls.sql" -Encoding utf8
git show 27b751d:admin-server/src/main/resources/schema.sql | Set-Content "$b/schema/legacy.sql" -Encoding utf8
Set-Location $s
mvn -B -ntp -DskipTests package *> "$b/package.log"
pwsh -NoProfile -File ./m5-checks.ps1 *> "$b/component5.log"
mvn -B -ntp -DskipTests install -am -pl mercury-mcp-server-spring-boot-starter *> "$b/install.log"
mvn -B -ntp -DskipTests -f examples/order-mcp-server/pom.xml package *> "$b/order.log"
pwsh -NoProfile -File ./m4-checks.ps1 -Python python.exe *> "$b/wheels.log"
$py = (Get-ChildItem .demo-runtime/m4-*/installed/Scripts/python.exe).FullName
pwsh -NoProfile -File ./m6-checks.ps1 *> "$b/component6.log"
mvn -B -ntp -DskipTests -pl mcp-gateway -am package *> "$b/fix-build.log"
pwsh -NoProfile -File ./m6-checks.ps1 *> "$b/fix-check.log"
```

M5/M6 组经 accept.original、admin_d.legacy 调用原 Live 入口，各自设置 MERCURY_M5_LIVE 或 MERCURY_M6_LIVE 为 isolated，参数 `-Live -Python $py`。每次只执行一个组。M6 完成后保留停写源，pages 从其独立副本复查管理、调用和部门投影。storage 只对本组副本使用临时 SQL 约束。stall 使用本组路径占位文件，outage 只中断自有注册中心，禁止在两次中断间额外调用预热。migrate 和 xmigrate 的备份由 SQL、合成 v1 文档、清点表和实时技术目录重建。

```powershell
foreach ($group in 'm5 m6 transfer aj ap xj xp ajfault apfault xjfault xpfault api adual xdual storage stall migrate xmigrate pages outage'.Split(' ')) {
    & $py -u checks/m7/e_run.py $b $n $group $sha $sha *> "$b/$group.log"
    & $py -u checks/m7/e_read.py $b
}
foreach ($tag in 'journal1','journal2') {
    $j = "$b/$tag"
    New-Item -ItemType Directory $j | Out-Null
    Copy-Item checks/m7/JournalE.java $j
    $g = "$s/mcp-gateway/target"
    $zip = [IO.Compression.ZipFile]::OpenRead((Get-ChildItem "$g/*.jar").FullName)
    try {
        foreach ($entry in $zip.Entries) {
            if ($entry.FullName -like 'BOOT-INF/lib/*.jar') {
                [IO.Compression.ZipFileExtensions]::ExtractToFile($entry,"$j/"+$entry.Name)
            }
        }
    } finally { $zip.Dispose() }
    Push-Location $j
    try {
        $cp = "$j;$g/classes;$j/*"
        javac -encoding UTF-8 -cp $cp -d . JournalE.java *> compile.log
        java -XX:ActiveProcessorCount=2 -XX:TieredStopAtLevel=1 -cp $cp demo.mercury.gateway.JournalE *> writer.log
    } finally { Pop-Location }
}
& $py -u checks/m7/e_review.py $b "$b/redacted"
Set-Location $src
```

e_read.py 读停写副本，local.json、query 与源库一样仅供本轮。e_review.py 依赖全部分组和 JournalE 输出。`--partial` 仅作中途诊断，不能作为最终通过证据。核对最新运行选择、命令退出码和敏感信息报告，补入首败分析、总耗时及清理事实后才可提交脱敏结果。计数以 traceId 去重，不累计重复运行、交叉引用、pages 读副本及旧库种子行。

每组 finally 按进程标记与目录退出。若仍有活动进程，先核实创建时间、PID、命令行和归属，不能按进程名批量处理。确认注册代理、监听与故障注入均已解除，所有临时 H2 文件可独占打开。留存必要的脱敏证据后，核实绝对路径为本次新建的目录且内无重解析点，再清理该临时目录、密钥、原始日志与备份。

## M7-F 单机复演

仅在独立 Git 工作树和全新隔离目录运行。先读 [执行清单](../../docs/V2.0_M7_F_RUNS.md) 与 [交付说明](../../docs/V2.0_DELIVERY.md)。关闭其他演示进程，手工核对 PID，禁止结束非本轮服务。安装本项目指定的 JDK、Maven、Python、Node 和 Chrome，设置 JAVA_HOME 与 PATH。准备包含 maven-clean-plugin 3.4.1 的已缓存第三方 Maven 仓库、第三方 Wheel 目录、npm 离线缓存、单独安装的 Playwright 1.55 目录和未使用数据的本机 Nacos 3.1.0 发行目录。不要设置服务覆盖变量、F_PILOT、F_ROUNDS 或 PYTHONOPTIMIZE。保持 Windows PowerShell 7 同一用户运行。

```powershell
# 给以下变量传入已核实的本地绝对路径。Work 和 Export 均须不存在
pwsh -NoProfile -File checks/m7/f_suite.ps1 -Work $work -NacosHome $n -Repository $repo -Wheels $wheels -Ui $ui -Chrome $chrome
if ($LASTEXITCODE) { throw "Inspect end.jsonl and the corresponding private logs" }
python checks/m7/f_export.py $work $export
if ($LASTEXITCODE) { throw 'Export blocked' }
python checks/m7/f_verify.py $export
if ($LASTEXITCODE) { throw 'Reconciliation blocked' }
python checks/m7/f_stats.py $export
```

- 工作树须干净，候选为启动时 HEAD。若插件来自单独镜像，用 -BuildSettings 传入本地 settings.xml，在激活的 profile 内声明同 ID 的 pluginRepository，保留 central，离线校验后执行。脚本从 Git 导出，独立运行 A 正反序、B 默认入口、C all、D 六组及 ux、E 二十组、两轮 JournalE、JournalF、专项和两个接入组。M7-B 与 C 子脚本各自重新构建，候选及其他阶段共同使用本轮导出构建的制品。迁移夹具固定 fc8c269、27b751d，B 旧版服务为 fe108e6。运行源码与业务制品不可替换。
- 逐条查看 start.jsonl、end.jsonl、各组 events.jsonl 和退出码。missingJar 与 invalidM4 预期非零并检查具体报错。其他非零必须保留并排查。仅在步骤之间中断且已完成步骤全部成功时使用 -Resume。若中途退出，先按 PID、创建时刻、标记和监听清理自有进程，封存原目录。失败轮不得覆盖。改动产品或驱动后重新冻结并完整复验。
- 诊断时可用本次 installed 解释器运行 `-u checks/m7/f_run.py <新工作根> <Nacos发行目录> <组名> <候选SHA>`。在该 SHA 的导出构建根目录调用，确保已有项目 JAR、独立订单 JAR 和安装到本轮 Maven 仓库的 Starter。组名为 xroute、aroute、outage、stop、apolicy、xpolicy、history、aload、xload、ateam、xteam。F_PILOT=1 仅做单会话预跑，不计正式负载。浏览器复演是 `admin_d.py` 的 ux 组，真实 Vite preview 要先完成 npm ci 和 build。
- 性能分组在本机串行执行。JVM 开关 `-Dmercury.measure=true` 记录各跳的数值时间和链路标识，默认关闭。f_stats 按档位和请求类型重算，分别保存开始数、窗口内完成数、尾部完成、拒绝、成功 QPS 和最近秩 P50/P95/P99。遇到断言、资源不足、超时或结果未知时停止对应负载，原始失败不能并入成功分位。诊断 Nacos 未使用第二次业务请求修复第一次请求的结果。
- f_export 仅用于完整候选，导出前后还需核查图片及动态标识。原始目录包含临时凭据、密钥、日志、浏览器配置和 H2，禁止交付。f_verify 验证内容摘要、各阶段最新组、矩阵、37 项映射和统计复算。真实多页无法触发时保留 NOT_RUN。通过脚本不能替代独立评审。
