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