# Mercury MCP Gateway 最小 Demo

[V2.0 接收索引](docs/V2.0_DELIVERY.md) · [M7-F 执行清单](docs/V2.0_M7_F_RUNS.md) · [分阶段验收计划](docs/V2.0_M7_TEST_PLAN.md)

Java 17 本机演示，支持可选的 Python 3.10 MCP Server。示例使用固定 Mock 令牌和合成业务数据。

| 模块 | 端口 | 职责 |
| --- | --- | --- |
| `entrance-gateway` | 8080 | Spring Cloud Gateway 鉴别 Bearer Token、覆盖内部头、记录入口请求并转发 HTTP |
| `mcp-gateway` | 19000 | 从 Nacos 动态同步目录，使用官方 SDK 注册和调用，Mercury 校验身份及权限 |
| `research-mcp-server` | 8081 | `queryResult(taskId)`，启动时通过官方 Registry 注册 |
| `customer-mcp-server` | 8082 | `queryCustomer(customerId)`，启动时通过官方 Registry 注册 |
| `python-mcp-server-poc` | 18084 | Python Starter 消费方，含 queryOrder、queryResult |
| `mcp-client-demo` | — | 官方 Java SDK 通过入口初始化会话、列工具并调用 |
| `admin-server` | 19090 | 管理身份、资产、审核发布、审计查询 |
| `admin-web` | 5173 | Vue 管理控制台 |

## M6

M6 评审结论 `V2.0_M6_ARCHITECTURE_CHANGES_REQUIRED`。M6-R1 架构有条件通过。冻结 V2.0 新功能。当前进度见 [M7 台账](docs/V2.0_M7_TEST_PLAN.md)及 [M7-A 实测](docs/V2.0_M7_A_ACCEPTANCE.md)。下文 NOT_RUN 为各开发阶段记录，真实联调与数据库迁移仍为 NOT_RUN。先读[治理设计](docs/V2.0_ADMIN_DESIGN.md)、[M7 隔离操作指南](docs/V2.0_ADMIN_GUIDE.md)和[审计设计](docs/V2.0_AUDIT_DESIGN.md)。严禁沿用未经核对的旧 H2、Nacos 或策略。下文历史阶段的命令只供 M7 在隔离环境执行。

管理后台使用独立身份。同步 Nacos 后依次设置归属、审核工具、编辑上架和曝光、逐条授权、提交策略、审核和发布。发布后核对 Gateway 加载版本与实际生效状态。旧业务 admin-token 不能访问管理接口。M3 / M4 的目录检查进程和 Gateway 须配置相同的专用 `MERCURY_CATALOG_KEY`。

## M5

M5 架构有条件通过。功能、双模式、真实注册、故障、脱敏和性能验证全部 **NOT_RUN**。仅限隔离的本机合成数据。禁止复用未核准的旧治理数据，见[历史迁移阻断项](docs/V2.0_ISSUES.md)。

1. [调用适配](docs/V2.0_GATEWAY_ADAPTATION.md)保留官方发现、选址和 SDK，按类型转发下游结果，单次调用不重放。`mercury.mcp.call-timeout-ms` 默认 10000，分别用于连接、初始化和工具请求，不是整个链路的总时限。
2. [可信身份](docs/V2.0_IDENTITY_CONTEXT.md)独立于权限模式。入口配置 `mercury.identity.source=MOCK`。仅 Gateway 进程设置 `MERCURY_GATEWAY_PRIVATE_KEY` 指向临时测试私钥，仅业务服务设置 `MERCURY_GATEWAY_PUBLIC_KEY` 指向对应公钥。未配密钥仍可调用原显式公开的合成工具，受保护订单默认拒绝。M4 Live 同样需要签名和验证，admin-token 必须得到 ACCESS_DENIED。
3. ADMIN 条件读取已发布内容，XINGYUN 读取本地文件。`MERCURY_POLICY_REFRESH_MS` 默认 100，来源异常退避最长 3200 毫秒，实际重试还受轮询周期及 I/O 超时影响。`MERCURY_POLICY_MIN_VERSION` 为部署侧维护的版本下限，默认 1。状态接口增加 sourceReads、minimumVersion，拒绝和在途审计见[公共契约](docs/V2.0_SERVER_CONTRACT.md)。
4. 订单示例使用不同的 source 验证路由。[专项策略](checks/m5/orders.yml) 为 JSON 语法的 YAML。只有 order-demo 的显式应用或已授权用户可查 DEMO-1，DEMO-2 返回 ACCESS_DENIED。来自其他应用的同名用户无授权，入口管理员虽有工具授权也不在业务范围。

### M7 执行 M5 用例

- JDK 17 和 Maven 3.9.x 在根目录运行 `mvn -DskipTests install -am -pl mercury-mcp-server-spring-boot-starter`、`mvn -DskipTests package` 和 `mvn -DskipTests -f examples/order-mcp-server/pom.xml package`。按 Python 示例说明将本次 Starter 和订单 Wheel 安装在独立 Python 3.10+ 环境中。
- `.\m5-checks.ps1` 运行 ForwardingChecks、M5Checks、M2Checks 和 PhaseOne/TwoChecks。涵盖原 SDK 会话与可控时钟、旧配置、条件读取、来源中断恢复、版本冲突、超期及重启下限。组件轮会启动隔离的本地测试进程，仅限 M7。
- 真实层须另备**全新专用** 127.0.0.1:8848 Nacos 3.1.0，public 命名空间，无历史数据，保留 8080、19000、19090、18086、18088、18089 空闲。勿与 M3/M4 并跑。指定已安装两个 Wheel 的解释器。

```powershell
$env:MERCURY_M5_LIVE='isolated'
.\m5-checks.ps1 -Live -Python 'C:\path\to\venv\Scripts\python.exe'
```

[驱动](checks/m5/live.py)创建独立 H2、本地策略、临时密钥和自有子进程。先 ADMIN 后停 Admin 再 XINGYUN，执行[身份矩阵](checks/m5/identity_matrix.py)、带计数的探针、撤权和日志扫描。探针专用授权仅在驱动内追加。只清理本轮子进程，Nacos 由环境负责人管理，技术定义会保留。检查 `.demo-runtime/m5-live-*/` 的各进程日志、执行计数、evidence.json 和退出码，并单独扫描外部 Nacos 日志。未完成对账或任一敏感标记泄漏均不得通过。M1–M4 原有验收仍单列。

## M4

[Python Starter](mercury-mcp-server-python-starter/README.md) 以 Wheel 交付。业务团队可复制[独立订单工程](examples/order-mcp-server-python/README.md)，使用 Python 3.10.9，配置名称、监听端口和 Nacos 地址，通过装饰器声明工具。服务 mercury-orders-python 使用 18088，第二实例 18089。原 [Python POC](python-mcp-server-poc/README.md) 保留 18084/18085 和原工具名。两个示例的安装步骤均使用已构建的 Wheel。

M4 架构有条件通过，所有功能用例均为 **NOT_RUN**。仅执行构建、依赖、安装、导入及静态检查。Java 和 Python 使用相同的[公共契约](docs/V2.0_SERVER_CONTRACT.md)。受保护工具默认拒绝。M5 的可信身份、错误转发和日志控制待 M7 复验。接入真实数据前须解决 [M3-P1-02](docs/V2.0_ISSUES.md)。

### M7 执行 M4 用例

1. 组件及模拟层使用 `.\m4-checks.ps1`。脚本在 `.demo-runtime/m4-<随机标识>` 创建干净的构建和安装环境，打包三个 Wheel，安装制品并检查依赖。pytest 从独立目录加载 Starter、订单示例及 POC，不使用 editable 安装。未选择的真实层会跳过。
2. 真实层须使用隔离全新 Nacos 3.1.0、默认 public、127.0.0.1:8848。按下方手动启动说明配置同一内部密钥，启动 XINGYUN Gateway 及入口。按 M5 身份契约准备测试密钥，Gateway 进程配置私钥，正常注册的 Java 订单服务和 m4-checks.ps1 所在终端配置对应公钥。在 Gateway 进程设置 `$env:MERCURY_PERMISSIONS_FILE=(Resolve-Path mercury-mcp-server-python-starter/tests/m4-permissions.yml).Path`。该专用策略只用于隔离验收，不要合并到历史策略。代理环境加入本机 gRPC 例外。
3. 按 Java 示例说明构建订单 JAR，一个终端正常启动，另一个终端本机模拟。以下各行分别在独立终端执行。保留 18088、18089 给测试子进程。

```powershell
java -jar examples/order-mcp-server/target/order-mcp-server-1.0.0.jar
java -jar examples/order-mcp-server/target/order-mcp-server-1.0.0.jar --server.port=18090 --spring.profiles.active=local-simulation --spring.ai.alibaba.mcp.nacos.register.enabled=false
.\m4-checks.ps1 -Live
```

4. `-Live` 在示例目录外的独立临时目录内启动已安装的订单模块，核对 Java/Python 同名路由、直连与转发、真实注册与重启、多实例、异常终止和退出。M3-P1-01 用例独立断言 isError，保留失败证据，不得按文本或已知风险豁免。核对 Gateway 的最终审计及各进程脱敏日志。完整故障轮使用 `.\m4-checks.ps1 -Live -Outage`，在控制台分别提示时由环境负责人停止、恢复同一隔离 Nacos，两个观察窗口各 180 秒。脚本不会终止外部 Nacos、Java 或网关进程。未执行故障轮则该项仍为 NOT_RUN。验收后正常关闭专用服务，保存日志与退出码。
5. M4-01 检查独立安装和服务接入，M4-02 检查工具语义、标志、上下文、业务执行数和日志，M4-03 检查注册冲突、清理、恢复及唯一性。详见[路线图](docs/V2.0_ROADMAP.md)。

## V2.0 M3 Java 业务服务接入

[Java Starter](mercury-mcp-server-spring-boot-starter/README.md) 提供 Spring Boot 自动装配。研发、客户示例只保留启动类、业务 Tool 和配置。新团队可复制[独立订单工程](examples/order-mcp-server/README.md)，使用 JDK 17 配置服务名、端口和注册中心。该工程独立于根 reactor，默认端口 18086。

```powershell
mvn -pl mercury-mcp-server-spring-boot-starter -am -DskipTests install
mvn -f examples/order-mcp-server/pom.xml -DskipTests package
```

工具注册只创建技术定义和实例。业务发布、曝光、主体授权仍由 ADMIN 或 XINGYUN 管理。带真实业务数据的工具还需实现可信来源和数据权限两个 Bean。两个历史 Java 工具仅演示合成数据，显式使用 `@PublicTool`，请限制业务端口的网络访问。参照 [Java/Python 契约](docs/V2.0_SERVER_CONTRACT.md)和 [M7 检查步骤](mercury-mcp-server-spring-boot-starter/README.md#m7)。M3 架构有条件通过，测试均为 NOT_RUN。

## V2.0 M2 业务发布与授权

M2 架构有条件通过，功能验证均为 NOT_RUN，统一留到 [M7](docs/V2.0_ROADMAP.md)。当前策略示例和迁移规则见下方“本地权限配置”。M1 的实测只对应历史基线。

## V2.0 M1 动态目录

按原方式启动 Java Demo 后，可按 [Python 接入步骤](python-mcp-server-poc/README.md) 新增第三个服务，无需重启 Gateway 或 Admin。授权后运行 `.\m1-checks.ps1 -Live`。只运行本地定向测试可去掉 `-Live`。依赖版本、实测链路和限制见 [M1 验收报告](docs/V2.0_M1_ACCEPTANCE.md)。

每个 Gateway 对应一个环境和 Nacos 命名空间。资产键为环境、命名空间、稳定服务名和原工具名。环境由 `mercury.mcp.environment` 指定，默认 local。不同环境请隔离注册中心或命名空间和策略源。MCP 对外名称沿用 `<服务名>_tools_<原工具名>`。名称组件只接受字母、数字、点、下划线和连字符，保留分隔符及重叠歧义名称会被拒绝。示例客户端自动调用面向单字符串参数工具，四参数格式可测试不可见工具直调。

Gateway 通过 Nacos Maintainer 分页发现，同步周期由 `mercury.mcp.catalog.refresh-ms` 配置，默认每次同步结束后 3000 ms。支持同命名空间的原生 MCP Streamable HTTP 和 SSE 服务引用。本轮实测 Streamable HTTP。没有健康实例、技术服务停用、目录无法确认时，同步后停止新调用。策略独立生效，未授权工具不展示，直接调用返回 `-32001`。两种权限来源保持原有模式。

## 版本

| 依赖 | 版本 |
| --- | --- |
| JDK / Maven | 17 / 3.9.x |
| Spring Boot | 3.5.10 |
| Spring Cloud BOM / Gateway | 2025.0.1 / 4.3.3 |
| Spring AI MCP WebMVC Starter | 1.1.2 |
| Spring AI Alibaba MCP Gateway / Registry Starters | 1.1.2.3 |
| MCP Java SDK | 0.17.0 |
| Nacos Client / Server | 3.1.0 / 3.1.0 |

Boot 版本与 Alibaba MCP Starter 的发布 POM 对齐，Cloud 2025.0.x 对应 Boot 3.5.x。MCP SDK 版本以 Spring AI 1.1.2 的实际发布依赖为准。参考 [官方网关示例](https://github.com/spring-ai-alibaba/examples/tree/main/spring-ai-alibaba-mcp-example/spring-ai-alibaba-mcp-nacos-example/server/mcp-nacos-gateway-example)、[Gateway 文档](https://java2ai.com/integration/1.x/mcps/nacos/nacos-gateway-mcp/)、[Nacos 自动注册手册](https://www.nacos.io/docs/latest/manual/user/ai/mcp-auto-register/) 和 [Cloud 发布说明](https://spring.io/blog/2025/12/17/spring-cloud-2025-0-1-aka-northfields-has-been-released)。

## Windows 一键启动

在 Windows PowerShell 或 PowerShell 7 中，从项目根目录直接运行启动脚本。脚本会识别已安装的 JDK 17，校验 `java.exe` 和 `javac.exe`，并为本次启动临时设置 Java 环境。也可以用 `JAVA_HOME` 指定 JDK。脚本优先复用各模块 `target` 下的 JAR，缺少时查找 Maven（含 Maven Wrapper 和 IntelliJ 自带 Maven）并构建。ADMIN 模式使用已安装的 Node.js，缺少前端依赖时会运行 `npm ci`。

```powershell
.\start-admin.ps1
.\status-demo.ps1
.\stop-demo.ps1
.\start-xingyun.ps1
.\status-demo.ps1
```

- **ADMIN** 启动 7 个组件。管理页面为 [127.0.0.1:5173](http://127.0.0.1:5173/)，管理令牌由环境注入或首次生成到当前用户 `%LOCALAPPDATA%\MercuryMcpDemo\admin.key`。首次使用按 M6 指南配置并审核发布，有效发布前 MCP 工具访问默认拒绝。
- **XINGYUN** 启动 5 个公共组件，加载内置 YAML 或 `MERCURY_PERMISSIONS_FILE` 指定的配置。两个模式均使用 [127.0.0.1:8080/mcp](http://127.0.0.1:8080/mcp) 作为 MCP 客户端连接地址。
- 两种模式先检查本机 Nacos。可用实例须是 3.1.0，使用服务端 `8848`、gRPC `9848` 和控制台 `8083`，并允许本 Demo 访问本地 MCP 注册 API。需要启动新实例时，脚本依次检查 `NACOS_HOME`、已有缓存、项目及本机常用目录。缺少有效发行包时下载官方 ZIP 并解压到 `.demo-runtime/nacos/nacos-server-3.1.0/`。后续复用已验证的缓存。 [Nacos 3.1.0 官方下载](https://download.nacos.io/nacos-server/nacos-server-3.1.0.zip)
- 自动启动使用官方 `startup.cmd -m standalone`。托管的 HTTP、gRPC 和控制台监听 `127.0.0.1`，配置和数据位于 `.demo-runtime/nacos-3.1.0`。发行包原有配置和数据独立保留。模式切换前运行 `stop-demo.ps1`。停止只处理本次 Demo 的进程，复用的 Nacos 继续运行。官方 3.1.0 的 `shutdown.cmd` 会关闭匹配的所有 Nacos JVM，因此托管实例按已核验的 PID 和启动时间关闭。
- 状态命令显示 Java 版本和路径、Nacos 版本、健康、归属和监听地址，以及 Gateway 权限来源和版本。按模式分类的应用日志位于 `.demo-runtime/logs`，托管 Nacos 日志位于 `.demo-runtime/nacos-3.1.0/logs`。停止后保留 H2、Nacos 数据和日志。
- 客户 MCP Server 默认使用 `8082`。如果被占用且 `18082` 可用，脚本会自动使用 `18082`。也可以用 `MERCURY_DEMO_CUSTOMER_PORT` 或 `MERCURY_DEMO_RESEARCH_PORT` 指定端口。脚本同步检查服务监听端口和 Nacos 注册端口。
- 脚本使用本地演示密钥。可在当前 PowerShell 中设置 `MERCURY_INTERNAL_KEY`、`MERCURY_ADMIN_TOKEN`、`MERCURY_ADMIN_PULL_KEY`、`MERCURY_CATALOG_KEY` 和 `MERCURY_AUDIT_KEY_FILE` 覆盖本机配置。使用自定义值时，运行状态命令的终端需提供相同的目录密钥和管理令牌。

## 手动启动顺序

手动启动时，先在本机启动独立的 Nacos 3.1.0。使控制台监听 `8083`，并按官方文档完成本地注册接口所需配置。在 Nacos 的 `bin` 目录运行 `startup.cmd -m standalone`，然后回到项目根目录构建。 [Nacos 3.1 快速开始](https://nacos.io/docs/v3.1/quickstart/quick-start/)

```powershell
mvn package
```

先分别启动两个业务进程。Nacos 控制台位于 [127.0.0.1:8083](http://127.0.0.1:8083/)，在 `public` 的 MCP 管理中确认 `mercury-research` 和 `mercury-customer` 各有一个工具，再启动 MCP Gateway 和入口。每条启动命令在独立终端执行。两个网关终端配置同一个本地内部密钥。

```powershell
java -jar research-mcp-server/target/research-mcp-server-0.1.0-SNAPSHOT.jar
java -jar customer-mcp-server/target/customer-mcp-server-0.1.0-SNAPSHOT.jar

$env:MERCURY_INTERNAL_KEY = 'local-demo-key-change-me'
java -jar mcp-gateway/target/mcp-gateway-0.1.0-SNAPSHOT.jar

$env:MERCURY_INTERNAL_KEY = 'local-demo-key-change-me'
java -jar entrance-gateway/target/entrance-gateway-0.1.0-SNAPSHOT.jar
```

也可以运行各模块的 `main`，或执行 `mvn -pl <模块> spring-boot:run`。IDE 中同样给两个网关设置该环境变量。

## 调用

```powershell
$client = 'mcp-client-demo/target/mcp-client-demo-0.1.0-SNAPSHOT.jar'
java -jar $client research-token
java -jar $client customer-token
java -jar $client admin-token
java -jar $client invalid-token
java -jar $client research-token mercury-customer_tools_queryCustomer denied-demo
```

前三条自动调用各自可见的工具，预期分别看到研发、客户和两个工具。第四条预期 HTTP 401。第五条用显式指定的工具名向 SDK 构造调用，预期 JSON-RPC 错误 `-32001`。Gateway 对外名称由官方组件拼成 `<Nacos 服务名>_tools_<原工具名>`。对照网关的 `mcp audit` 和两个业务进程的 `mcp requestId=...` 日志确认真实调用与拒绝结果。

## 本地权限配置（Phase 1）

各阶段的定向测试和本机端到端结果见 [Phase 1–3 验收记录](docs/PHASE_01_02_03_VALIDATION.md)。

Gateway 通过 `mercury.mcp.permission.mode` 启动时选择权限来源，默认值为 `XINGYUN`，本节说明本地模式。通过 `MERCURY_PERMISSIONS_FILE` 指定外部 YAML，或使用随包的 [默认策略](mcp-gateway/src/main/resources/mercury-permissions.yml)。外部配置更新请写入同目录临时文件，再原子替换目标文件。初次加载无有效版本时默认拒绝，后续轮询继续尝试，运行中加载失败只在有效期内保留最后有效版本。

### v2 策略契约

- ADMIN 的 JSON 和 XINGYUN 的 YAML 都使用 `schemaVersion: 2`、正整数 `version`、`assets`、`grants`，可选 `publishedAt` 和 `expiresAt`。时间写成带引号的 ISO 8601 UTC 字符串，省略可选字段时不传 null。输入上限统一为 1 MiB（UTF-8 字节），覆盖原 16 KiB 限制，Admin 发布时也校验实际序列化大小。
- 每个资产声明包含 `asset`、`published`（业务上架）、`exposure`（允许曝光）。资产键由 `environment`、`namespace`、`serverId`、`originalToolName` 组成。两项开关均为 true、存在可用实例且授权有效才可见、可调用。未声明和新发现的工具默认关闭。
- 每条授权必须完整引用同批声明的资产并绑定一个 `application`、`subjectType`、`subjectId` 和 `enabled`。支持 USER、DEPARTMENT、ROLE、APPLICATION。仅无用户的可信纯应用请求可匹配 APPLICATION，主体 ID 必须等于应用标识。可选 `validFrom` 含起点，`validUntil` 不含终点。省略端点表示该侧无限制。
- 策略可以预声明暂未注册的资产。未注册、技术异常或不在本部署环境和命名空间的资产不会获得路由。授权引用未声明资产、重复资产、无效时间区间、重复键、未知字段或非法枚举会导致整批拒绝。
- 快照只接受递增版本或同版本同内容。重复版本仅刷新来源确认时间，旧版、同版异内容和无效更新不延长有效期。按最后一次成功确认加 `MERCURY_POLICY_MAX_STALE_MS`（默认 300000 毫秒）和 `expiresAt` 的较早时间失效。来源恢复后可用相同内容重新确认，绝对过期后须发布有效新版本。版本比较和缓存限当前进程，重启后重新向指定来源取数。
- 通过 Admin 的 `GET /api/admin/gateway/status` 查看模式、作用域、加载版本、发布时间、加载及确认时间、有效截止时间、是否生效和同步错误。每次请求固定一份策略、技术目录和判断时间，原会话的下一次请求重新判断。在途调用按准入版本记录 admitted 和最终结果。

### 旧配置迁移

**复用历史数据前必须处理 [M2-P1-01](docs/V2.0_ISSUES.md)。** 旧格式读取时的自动转换无法证明上架状态。先隔离并核对旧 YAML、H2 与 Nacos 历史下架记录，无法确认的资产保持关闭。未经确认不要让启动脚本复用旧数据。

1. 迁移前核对 M1 在 Nacos 中下架的工具。M2 不再读取工具元数据的 enabled 作为业务状态，须先将这些工具写为 `published: false`，避免旧曝光配置重新放行。
2. v1 的单应用规则按原服务器、原工具和 namespace 映射到 local 环境。exposure 同时初始化 published 和 exposure，用户、角色、部门逐条展开。多应用数组无法还原配对，拒绝加载，须人工拆为独立规则。无 schema 的 applicationGrants / grants 仅按随包示例短名迁移到 mercury-demo，不扩散到同名服务。其他环境显式改写四维键。
3. 参照[默认 v2 YAML](mcp-gateway/src/main/resources/mercury-permissions.yml)合并资产及授权，递增版本。ADMIN 通过草稿和发布生成新版本，XINGYUN 在同目录原子替换。旧 H2 必须隔离，在新库人工复核重建。迁移前备份旧配置和 H2。

## 双模式身份 Mock（Phase 4）

两种模式都由入口将固定 Mock 令牌映射为 Mock 身份。客户端只提交 Bearer Token。入口覆盖内部身份头，MCP Gateway 验证内部共享密钥，并把每个会话绑定到用户和应用。

| 测试令牌 | 用户 | 部门 | 角色 | 应用 |
| --- | --- | --- | --- | --- |
| `research-token` | `research` | `research` | — | `mercury-demo` |
| `customer-token` | `customer` | `customer` | — | `mercury-demo` |
| `admin-token` | `admin` | `administration` | `mcp-admin` | `mercury-demo` |
| `application-token` | — | — | — | `mercury-job` |

XINGYUN 模式可以在 Admin 停止时启动。ADMIN 模式运行中拉取失败时仅在有效期内使用进程内最后有效快照。历史验证结果见 [Phase 4 联合验收](docs/PHASE_04_DUAL_MODE.md)。

## Admin 管理与发布

M6 替代 Phase 2、3 的直接发布流程。手动启动前在 Admin 和 Gateway 配置同一受控 `MERCURY_AUDIT_KEY_FILE`，在 Admin 设置 `MERCURY_ADMIN_TOKEN`、`MERCURY_ADMIN_PULL_KEY` 和 `MERCURY_CATALOG_KEY`，在 ADMIN Gateway 设置同一拉取与目录凭据、`MERCURY_MCP_PERMISSION_MODE=ADMIN` 及独立的入口凭据、审计密钥文件。前端在 admin-web 下执行 `npm ci` 和 `npm run dev`，仅连接本机服务。详见[接入步骤与接口](docs/V2.0_ADMIN_GUIDE.md)。

平台全量草稿和受限单工具修改都要求 expectedRevision。提交、审核和发布都要求 draftRevision。历史快捷 lifecycle 只修改已有草稿声明的上架位，后续须提交审核和发布。旧 Gateway enable/disable 写接口返回 405。授权且曝光的下架或离线工具直调返回 -32002，隐藏、未授权或策略失效返回 -32001。XINGYUN 修改本地 published 并递增版本，两种方式均不改 Nacos。

## M7 待执行的 M2 用例

本阶段只编译用例。M7 先打包后执行 `.\m1-checks.ps1 -M2`，通过隔离 SDK 会话和可控时钟检查 M2-01 至 M2-03。真实 Nacos 补测使用 `.\m1-checks.ps1 -M2Live`，会先执行上述本地用例，再访问独立 ADMIN 环境。须设置该环境的 MERCURY_ADMIN_TOKEN，保证 public 下研发工具已对管理员发布、曝光并授权，无未发布草稿。脚本下架并恢复研发工具，保留两次版本记录，独立回读原始定义和健康实例。不得指向共享业务环境。

## 调用链与源码阅读顺序

1. `McpClientDemo.main` → SDK `initialize`、`listTools`、`callTool` → `EntranceApplication.bearerAuthentication`、`mcpRoute`。入口保留 MCP 会话头及响应流。
2. `McpGatewayApplication.webMvcStreamableServerRouterFunction` 校验内部凭据、绑定会话归属并提取本次身份 → `PermissionTransport.AuthorizedSession.responseStream` 按四维资产、发布状态、健康实例和独立授权规则检查调用 → `ToolResponseTransport.send` 过滤 SDK 的类型化列表并记录结果。
3. 官方 `NacosMcpRegister` 注册服务和工具。`ToolAdministration.refresh` 经 `ToolCatalog.discover` 读取定义和实例，`GatewayToolRegistry` 使用官方 SyncToolSpecification 注册回调，`DownstreamCalls` 选址、初始化、签发上下文并调用 SDK 客户端，`GatewayResults` 保留结构和错误，`Admission` 记录派发及最终状态。

Alibaba Gateway 1.1.2.3 的 `McpGatewayToolManager` 用于操作共享目录，SDK 默认 `tools/list` 读取该目录。此版本缺少身份维度的列表与调用拦截接口。Demo 采用 SDK 的 `McpStreamableServerTransportProvider` 和会话工厂包装，对已解码的消息做授权并保留默认会话、工具注册和路由。升级 SDK 时需重新验证该包装。另一种方案是在协议边界加类型化代理，代价是多一层 MCP 会话。全局工具启停继续用于注册目录管理。

## V1 历史验证（M1 改造前）

在 Java 17.0.12 / Maven 3.9.16 下完成五模块打包。测试机无可用 Docker CLI，使用 Nacos 3.1.0 官方单机发行包完成联调，Docker Compose 启动路径尚未实测。

| 验收项 | 实测结果 |
| --- | --- |
| 独立业务进程与自动注册 | 8081 和 8082 分别启动。Nacos 控制台 API 返回两个服务及各自的工具定义 |
| Gateway 聚合与 SDK 连接 | 加载两个工具。SDK 从 8080 完成初始化并协商 MCP 2025-06-18 |
| 三种身份 | 研发和客户各列出并调用一个工具，管理员列出并调用两个工具 |
| 拒绝 | 无效令牌及缺少有效内部凭据的直连返回 HTTP 401。手写跨部门调用返回 JSON-RPC `-32001`，伪造身份头无效，拿其他身份的会话 ID 返回 HTTP 404 |
| 业务执行 | 两个业务进程均记录了 `id=demo-001` 的执行日志。客户服务无越权测试 ID 的执行记录 |

停止研发模拟进程后，再次调用研发工具返回官方 Gateway 的无可用实例错误文本，Mercury 记录了 `outcome=failed`。该版本可能给错误文本附带 `isError=false`，Demo 保留原响应并在审计中标记失败。当时白名单只覆盖两个示例工具。

## M6-R1 验收准备

只在隔离 M7 环境执行。管理审计按 RELEASE 查询正式发布差异，按 DRAFT 查看编辑轨迹。原有业务资产跨部门转移及重新拒绝须确认网关已加载撤权版本。前端状态超时后失效，写请求结果不明时按修订号、请求标识和版本复核。已有 M6 库只在备份副本验证升级，详见[审计设计](docs/V2.0_AUDIT_DESIGN.md)。M5、M6 Live 需各自全新 Nacos，禁止并行复用。

M7 保留 `.\m1-checks.ps1` 及其 `-Live`、`-M2`、`-M2Live` 入口。M3、M4、M5、M6 沿用各自 `m数字-checks.ps1` 默认及 `-Live` 入口。M3/M4 共用 Gateway 目录凭据，M2Live 需已完成归属、审核和初始发布的专用环境。M5 补核内外元数据白名单、执行证据、拒绝码和原会话恢复，M6 补核授权、撤权、审计恢复、转移与前端超时。Live 和浏览器 NOT_RUN。
