# Gateway 工具动态上下架验收报告

测试日期 2026-12-03（香港时间）。使用 Java 17.0.12、Spring AI Alibaba MCP Gateway 1.1.2.3、MCP Java SDK 0.17.0 和本机 Nacos 3.1.0。两个业务 Server 继续使用自动注册。正常流程通过真实本机 Nacos 和两个业务进程测试。故障流程通过测试专用的 Gateway 进程注入异常，管理 HTTP 请求、Nacos 回读、MCP 请求及业务日志仍走本地真实链路。

## 管理接口

统一入口为 `http://127.0.0.1:8080`，请求头为 `Authorization: Bearer admin-token`。短工具名和 Gateway 工具名均可用作路径参数。

| 方法与路径 | 用途 |
| --- | --- |
| `GET /admin/mcp/tools` | 查看名称、服务、描述、启用状态和最近变更时间 |
| `GET /admin/mcp/tools/{toolName}/status` | 对照 Nacos 状态、SDK 注册表、调用开关及最近一次同步结果 |
| `POST /admin/mcp/tools/{toolName}/disable` | 下架 |
| `POST /admin/mcp/tools/{toolName}/enable` | 上架 |

```powershell
$base = 'http://127.0.0.1:8080/admin/mcp/tools'
$auth = @{ Authorization = 'Bearer admin-token' }
Invoke-RestMethod $base -Headers $auth
Invoke-RestMethod "$base/queryResult/disable" -Method Post -Headers $auth
Invoke-RestMethod "$base/queryResult/status" -Headers $auth
Invoke-RestMethod "$base/queryResult/enable" -Method Post -Headers $auth
```

## 实测结果

| 验收项目 | 结果 | 实际证据 |
| --- | --- | --- |
| A 初始可用 | PASS | 管理列表返回 `queryResult` 和 `queryCustomer`，两者在 Nacos 和 Gateway 注册表均启用。研发返回 `admin-A-d7bffd92 status=COMPLETED` |
| B 管理接口下架并同步 Nacos | PASS | 下架响应和状态查询均为 `nacosEnabled=false, gatewayRegistered=false, callable=false, inSync=true`。独立读取 Nacos 控制台 API 确认 `queryResult.enabled=false` |
| B 动态移除 | PASS | 下架后在原 MCP 会话执行 `tools/list`，仅返回 `mercury-customer_tools_queryCustomer` |
| B 旧名称拦截 | PASS | 直接向 `mercury-research_tools_queryResult` 发起 `tools/call`，返回 JSON-RPC `-32002 / Tool is offline`。网关日志记录 `outcome=denied reason=TOOL_OFFLINE` |
| B 研发未收到请求 | PASS | 研发业务日志不存在该次请求的唯一入参 `admin-B-denied-d7bffd92`。客户工具同阶段成功执行 `admin-B-control-d7bffd92` |
| C 重新上架并恢复列表 | PASS | 管理接口、Nacos 回读和 SDK 注册表均为启用。原会话列表恢复两个工具。研发执行 `admin-C-d7bffd92`，客户执行 `admin-C-control-d7bffd92` |
| C 会话保持 | PASS | B、C 使用 A 阶段取得的同一 `Mcp-Session-Id`，Gateway PID 始终为 `15996` |
| D Gateway 重启持久化 | PASS | 下架后 Gateway PID 从 `15996` 变为 `20516`。Nacos 仍为 false，最近状态变更时间 `2026-12-03T00:49:00.748113400Z` 保持原值。重启后新会话仅列出客户工具，经管理接口上架后研发成功执行 `admin-D-d7bffd92` |
| E 不存在工具与管理员权限 | PASS | 未知工具返回 `404 / UNKNOWN_TOOL`。客户令牌和伪造管理员头均返回 403，无有效令牌或绕过入口直连返回 401 |
| E 重复操作 | PASS | 连续两次下架和连续两次上架均成功，重复请求保留首次状态变更时间 |
| E Nacos 写入故障 | PASS | 注入写入异常后，下架返回 `503 / NACOS_UPDATE_FAILED`。独立回读 Nacos 和 Gateway 注册表均仍启用，MCP 保持可见 |
| E Gateway Registry 故障 | PASS | 持久化已为 false，注入注册表异常后返回 `503 / GATEWAY_REGISTRY_FAILED`。管理状态为 `gatewayRegistered=true, callable=false, inSync=false`。原会话隐藏该工具，旧工具名仍返回 `-32002`，研发日志无 `admin-E-denied-d7bffd92`。移除故障后重复下架修复注册表，再次上架可执行 `admin-E-retry-d7bffd92` |
| E 并发上下架 | PASS | 两个线程同时提交启用与禁用，两次响应均反映各自提交时的一致状态。此轮最后提交的是禁用，随后独立回读 Nacos、管理状态和 MCP 列表均确认下架 |

A–E 均通过。验收结束后恢复普通 Gateway 进程，两个工具均已上架，并由官方 Java SDK 再次调用成功。五模块 Maven 打包在隔离目录全部通过，以避开 Windows 对运行中业务 JAR 的文件锁。发布 JAR 未包含故障注入类。

## 调用链与状态同步

`EntranceApplication` 校验测试令牌并覆盖内部身份头 → `ToolAdminRoutes` 校验内部共享密钥与管理员角色 → `ToolAdministration.change` 在共享锁内暂时关闭目标工具的调用入口 → `ToolCatalog` 通过官方 `NacosMcpOperationService.updateMcpServer` 持久化并独立回读 → `GatewayToolRegistry` 通过官方 `NacosMcpSyncGatewayToolsProvider` 加入或移除工具 → 回读 `McpSyncServer.listTools` 校验注册状态。

`PermissionTransport` 在每个调用请求重新检查身份白名单与工具可调用状态，然后才交给官方工具处理器。注册表故障期间以调用拦截兜底，并返回 503 和状态差异。重复提交同一操作可补齐未完成的注册表更新。状态变更时间存入 Nacos 工具元数据。最近一次同步错误为网关进程内记录，由 `inSync` 反映当前一致性。

官方组件负责发现、轮询、注册表实际增删及下游 MCP 调用。新增代码负责管理员鉴权、状态持久化编排、串行化和调用入口二次拦截。启动时把缺省工具状态补写为显式启用，保留既有显式禁用。管理请求主动更新运行时注册表，无需等待官方轮询。轮询处理这两个工具时也持同一把锁，并重读 Nacos，避免旧轮询结果覆盖已完成的管理操作。[Gateway 1.1.2.3 发布源码](https://repo.maven.apache.org/maven2/com/alibaba/cloud/ai/spring-ai-alibaba-mcp-gateway/1.1.2.3/spring-ai-alibaba-mcp-gateway-1.1.2.3-sources.jar) · [Nacos 3.1 运维 API](https://www.nacos.io/docs/v3.1/manual/admin/admin-api/)

## 范围与限制

目前验证的是单 Gateway 实例和两个 Demo 工具。同一实例的管理操作与官方轮询串行执行。多 Gateway 或同时由其他进程写入同一 Nacos 服务定义的场景尚未验证。已获准进入业务处理的请求可能执行完毕。上下架无需重连，Gateway 进程重启后 SDK 内存会话需要重新初始化。故障用例验证的是测试进程注入的边界异常。

## 修改文件

- `entrance-gateway/.../EntranceApplication.java` 增加管理路由，复用令牌验证和受控身份传递。
- `mcp-gateway/.../McpGatewayApplication.java` 和 `InternalIdentity.java` 共用内部身份验证。
- `mcp-gateway/.../ToolAdminRoutes.java`、`ToolAdministration.java`、`ToolCatalog.java`、`GatewayToolRegistry.java` 实现管理 API、持久化和运行时同步。
- `mcp-gateway/.../PermissionTransport.java` 增加下架工具的列表过滤和调用拦截。
- `mcp-gateway/src/test/.../FaultInjectionGateway.java` 提供仅供本地验收启动的故障注入入口。
- `README.md`、`TOOL-LIFECYCLE-TEST.md` 记录接口与实测证据。
