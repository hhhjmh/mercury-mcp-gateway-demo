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
