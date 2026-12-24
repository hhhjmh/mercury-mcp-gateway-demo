# Mercury MCP Gateway 最小 Demo

Java 17 本机演示，支持可选的 Python 3.10 MCP Server。示例使用三个固定测试令牌和合成业务数据。

| 模块 | 端口 | 职责 |
| --- | --- | --- |
| `entrance-gateway` | 8080 | Spring Cloud Gateway 鉴别 Bearer Token、覆盖内部头、记录入口请求并转发 HTTP |
| `mcp-gateway` | 19000 | 从 Nacos 动态同步目录，复用官方 Gateway 注册和调用，Mercury 校验身份及权限 |
| `research-mcp-server` | 8081 | `queryResult(taskId)`，启动时通过官方 Registry 注册 |
| `customer-mcp-server` | 8082 | `queryCustomer(customerId)`，启动时通过官方 Registry 注册 |
| `python-mcp-server-poc` | 18084 | 可选 FastMCP 服务，含 queryOrder、queryResult |
| `mcp-client-demo` | — | 官方 Java SDK 通过入口初始化会话、列工具并调用 |

## V2.0 M1 动态目录

按原方式启动 Java Demo 后，可按 [Python 接入步骤](python-mcp-server-poc/README.md) 新增第三个服务，无需重启 Gateway 或 Admin。授权后运行 `.\m1-checks.ps1 -Live`。只运行本地定向测试可去掉 `-Live`。依赖版本、实测链路和限制见 [M1 验收报告](docs/V2.0_M1_ACCEPTANCE.md)。

每个 Gateway 对应一个环境和 Nacos 命名空间。资产键为环境、命名空间、稳定服务名和原工具名。环境由 `mercury.mcp.environment` 指定，默认 local。不同环境请隔离注册中心或命名空间和策略源。MCP 对外名称沿用 `<服务名>_tools_<原工具名>`。名称组件只接受字母、数字、点、下划线和连字符，保留分隔符及重叠歧义名称会被拒绝。示例客户端自动调用面向单字符串参数工具，四参数格式可测试不可见工具直调。

Gateway 通过 Nacos Maintainer 分页发现，同步周期由 `mercury.mcp.catalog.refresh-ms` 配置，默认每次同步结束后 3000 ms。支持同命名空间的原生 MCP Streamable HTTP 和 SSE 服务引用。本轮实测 Streamable HTTP。没有健康实例、服务或工具停用、目录无法确认时，同步后停止新调用。策略独立生效，未授权工具不展示，直接调用返回 `-32001`。两种权限来源保持原有模式。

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

- **ADMIN** 启动 7 个组件。管理页面为 [127.0.0.1:5173](http://127.0.0.1:5173/)，默认本地管理令牌为 `mercury-demo-admin-local`。首次启动需在权限管理中保存并发布策略，有效发布前 MCP 工具访问默认拒绝。
- **XINGYUN** 启动 5 个公共组件，加载内置 YAML 或 `MERCURY_PERMISSIONS_FILE` 指定的配置。两个模式均使用 [127.0.0.1:8080/mcp](http://127.0.0.1:8080/mcp) 作为 MCP 客户端连接地址。
- 两种模式先检查本机 Nacos。可用实例须是 3.1.0，使用服务端 `8848`、gRPC `9848` 和控制台 `8083`，并允许本 Demo 访问本地 MCP 注册 API。需要启动新实例时，脚本依次检查 `NACOS_HOME`、已有缓存、项目及本机常用目录。缺少有效发行包时下载官方 ZIP 并解压到 `.demo-runtime/nacos/nacos-server-3.1.0/`。后续复用已验证的缓存。 [Nacos 3.1.0 官方下载](https://download.nacos.io/nacos-server/nacos-server-3.1.0.zip)
- 自动启动使用官方 `startup.cmd -m standalone`。托管的 HTTP、gRPC 和控制台监听 `127.0.0.1`，配置和数据位于 `.demo-runtime/nacos-3.1.0`。发行包原有配置和数据独立保留。模式切换前运行 `stop-demo.ps1`。停止只处理本次 Demo 的进程，复用的 Nacos 继续运行。官方 3.1.0 的 `shutdown.cmd` 会关闭匹配的所有 Nacos JVM，因此托管实例按已核验的 PID 和启动时间关闭。
- 状态命令显示 Java 版本和路径、Nacos 版本、健康、归属和监听地址，以及 Gateway 权限来源和版本。按模式分类的应用日志位于 `.demo-runtime/logs`，托管 Nacos 日志位于 `.demo-runtime/nacos-3.1.0/logs`。停止后保留 H2、Nacos 数据和日志。
- 客户 MCP Server 默认使用 `8082`。如果被占用且 `18082` 可用，脚本会自动使用 `18082`。也可以用 `MERCURY_DEMO_CUSTOMER_PORT` 或 `MERCURY_DEMO_RESEARCH_PORT` 指定端口。脚本同步检查服务监听端口和 Nacos 注册端口。
- 脚本使用本地演示密钥。可在当前 PowerShell 中设置 `MERCURY_INTERNAL_KEY`、`MERCURY_ADMIN_TOKEN` 和 `MERCURY_ADMIN_PULL_KEY` 覆盖默认值。使用自定义值时，运行状态命令的终端需提供相同的内部密钥和管理令牌。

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

前三条自动调用各自可见的工具，预期分别看到研发、客户和两个工具。第四条预期 HTTP 401。第五条用显式指定的工具名向 SDK 构造调用，预期 JSON-RPC 错误 `-32001`。Gateway 对外名称由官方组件拼成 `<Nacos 服务名>_tools_<原工具名>`。对照网关的 `mcp audit` 和两个业务进程的 `business service=...` 日志确认真实调用与拒绝结果。

## 本地权限配置（Phase 1）

各阶段的定向测试和本机端到端结果见 [Phase 1–3 验收记录](docs/PHASE_01_02_03_VALIDATION.md)。

Gateway 通过 `mercury.mcp.permission.mode` 启动时选择权限来源，默认值为 `XINGYUN`，本节说明本地模式。通过 `MERCURY_PERMISSIONS_FILE` 指定外部 YAML，或使用随包的 [默认策略](mcp-gateway/src/main/resources/mercury-permissions.yml)。外部配置更新请写入同目录临时文件，再原子替换目标文件。初次加载失败会阻止启动，运行时加载失败会保留最后有效版本。

新策略用 `schemaVersion: 1`、递增的 `version` 和 `servers → tools → permission`。每个工具必须显式设置 `exposure`，且应用规则与用户、角色、部门之一同时命中才能使用。无规则、隐藏和未配置工具在列表中不可见，直接调用返回 `-32001`。上下架仍由 Nacos 与 Gateway 生命周期接口管理。旧版 `applicationGrants` 和 `grants` YAML 仍可读。迁移文件时请使用更高的策略版本。

## 双模式身份 Mock（Phase 4）

两种模式都由入口将三个固定测试令牌映射为 Mock 身份。客户端只提交 Bearer Token。入口覆盖内部身份头，MCP Gateway 验证内部共享密钥，并把每个会话绑定到用户和应用。

| 测试令牌 | 用户 | 部门 | 角色 | 应用 |
| --- | --- | --- | --- | --- |
| `research-token` | `research` | `research` | — | `mercury-demo` |
| `customer-token` | `customer` | `customer` | — | `mercury-demo` |
| `admin-token` | `admin` | `administration` | `mcp-admin` | `mercury-demo` |

XINGYUN 模式可以在 Admin 停止时启动。ADMIN 模式运行中拉取失败时继续使用进程内最后有效快照。验证结果见 [Phase 4 联合验收](docs/PHASE_04_DUAL_MODE.md)。

## Admin 权限发布（Phase 2）

Admin Backend 默认监听 `127.0.0.1:19090`，使用文件型 H2（`./data/mercury-admin`）。可通过 `MERCURY_ADMIN_DB_URL` 指定其他 H2 文件位置。启动前设置两个不同的测试密钥 `MERCURY_ADMIN_TOKEN` 和 `MERCURY_ADMIN_PULL_KEY`，分别用于管理请求与 Gateway 读取。密钥通过运行环境注入。

```powershell
mvn -pl admin-server,mcp-gateway -am package
java -jar admin-server/target/admin-server-0.1.0-SNAPSHOT.jar
```

启动 Gateway 前设置 `MERCURY_MCP_PERMISSION_MODE=ADMIN`，给它提供同一个 `MERCURY_ADMIN_PULL_KEY` 及原有内部密钥。默认 Admin 地址为 `http://127.0.0.1:19090`，可以用 `MERCURY_ADMIN_URL` 覆盖。模式只在启动时选择。ADMIN 冷启动未加载策略时，列表为空且工具调用被拒绝。拉取失败时保留进程内最后有效快照，重新连通后继续同步。XINGYUN 继续读取本地 YAML。

| API | 用途 |
| --- | --- |
| `PUT /api/admin/policy/draft` | 保存 JSON 草稿，结构与 Phase 1 YAML 相同。提交的 `version` 只需为正整数，发布版本由服务端分配。响应包含草稿 `revision` |
| `GET /api/admin/policy/draft` | 读取最近保存的草稿和修订号 |
| `POST /api/admin/policy/publish?draftRevision=<revision>` | 发布指定的当前草稿。草稿过期返回 409，重复发布同一个修订返回原版本 |
| `GET /api/admin/policy/current` | 读取当前已发布配置，无发布版本时返回 404 |
| `GET /api/admin/policy/versions` 和 `GET /api/admin/policy/versions/{version}` | 列出发布历史和查看指定版本 |
| `GET /internal/permissions/current` | Gateway 专用，只返回已发布快照 |

管理接口带 `Authorization: Bearer <MERCURY_ADMIN_TOKEN>`，内部拉取接口使用 `MERCURY_ADMIN_PULL_KEY`。保存草稿不会改变已发布快照或 Nacos 状态。

## Admin 前端（Phase 3）

先启动 Nacos、两个 MCP Server、Gateway 和 Admin Backend。Admin 与 Gateway 使用相同的 `MERCURY_INTERNAL_KEY` 和 Nacos 命名空间，默认 `public`。本机地址可通过 `MERCURY_ADMIN_NACOS_URL` 和 `MERCURY_ADMIN_GATEWAY_URL` 覆盖。

```powershell
cd admin-web
npm ci
npm run dev
```

打开 `http://127.0.0.1:5173/`，输入 Admin Backend 的管理令牌。Vite 将 `/api/admin` 转发至本机 `19090`，可用 `MERCURY_ADMIN_WEB_PROXY` 修改目标。`npm run build` 检查 TypeScript 并生成前端产物。

工具目录实时读取 Nacos。Gateway 可管理的工具提供上下架操作，其他工具仍可查看目录和编辑权限草稿。暴露状态与权限需保存草稿并发布后才会被 ADMIN 模式加载。系统设置中的模式只用于导出下次启动配置。

## 工具上下架

管理接口通过 `8080` 的 `/admin/mcp/tools` 暴露，使用 `Authorization: Bearer admin-token`。查询工具状态用 `GET /admin/mcp/tools/mercury-research_tools_queryResult/status`，上下架将末段改为 `enable` 或 `disable` 并使用 POST。短名仅在唯一时可用，同名返回 HTTP 409。工具下架后，使用旧名字调用返回 MCP 错误 `-32002`。接口示例、状态同步机制及实测证据见 [工具上下架验收报告](TOOL-LIFECYCLE-TEST.md)。

## 调用链与源码阅读顺序

1. `McpClientDemo.main` → SDK `initialize`、`listTools`、`callTool` → `EntranceApplication.bearerAuthentication`、`mcpRoute`。入口保留 MCP 会话头及响应流。
2. `McpGatewayApplication.webMvcStreamableServerRouterFunction` 校验内部凭据、绑定会话归属并提取本次身份 → `PermissionTransport.AuthorizedSession.responseStream` 按白名单授权调用 → `ToolResponseTransport.applyPermissionAndAudit` 过滤 SDK 的类型化列表并记录结果。
3. 官方 `NacosMcpRegister` 注册服务和工具。`ToolAdministration.refresh` 经 `ToolCatalog.discover` 读取定义和实例，`GatewayToolRegistry` 通过官方 `NacosMcpSyncGatewayToolsProvider` 增删工具，`NacosMcpGatewayToolCallback.handleMcpStreamProtocol` 创建下游 SDK 客户端、初始化、调用并关闭 → 目标 Server 的 `Tools.queryResult` 或 `Tools.queryCustomer`。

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
