# Mercury MCP Gateway 最小 Demo

Java 17，五个独立 Maven 模块。所有应用和 Compose 映射端口均使用 IPv4 回环地址。示例使用三个固定测试令牌和两套模拟数据。

| 模块 | 端口 | 职责 |
| --- | --- | --- |
| `entrance-gateway` | 8080 | Spring Cloud Gateway 鉴别 Bearer Token、覆盖内部头、记录入口请求并转发 HTTP |
| `mcp-gateway` | 19000 | 官方 Gateway 发现和聚合 Nacos 工具并调用下游，Mercury 检查身份及工具白名单 |
| `research-mcp-server` | 8081 | `queryResult(taskId)`，启动时通过官方 Registry 注册 |
| `customer-mcp-server` | 8082 | `queryCustomer(customerId)`，启动时通过官方 Registry 注册 |
| `mcp-client-demo` | — | 官方 Java SDK 通过入口初始化会话、列工具并调用 |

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

## 启动顺序

在项目根目录启动 Nacos 并构建：

```powershell
docker compose up -d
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

## 工具上下架

管理接口通过 `8080` 的 `/admin/mcp/tools` 暴露，使用 `Authorization: Bearer admin-token`。查询工具状态用 `GET /admin/mcp/tools/queryResult/status`，上下架用 `POST /admin/mcp/tools/queryResult/enable` 或 `POST /admin/mcp/tools/queryResult/disable`。工具下架后，使用旧名字调用返回 MCP 错误 `-32002`。接口示例、状态同步机制及实测证据见 [工具上下架验收报告](TOOL-LIFECYCLE-TEST.md)。

## 调用链与源码阅读顺序

1. `McpClientDemo.main` → SDK `initialize`、`listTools`、`callTool` → `EntranceApplication.bearerAuthentication`、`mcpRoute`。入口保留 MCP 会话头及响应流。
2. `McpGatewayApplication.webMvcStreamableServerRouterFunction` 校验内部凭据、绑定会话归属并提取本次身份 → `PermissionTransport.AuthorizedSession.responseStream` 按白名单授权调用 → `ToolResponseTransport.applyPermissionAndAudit` 过滤 SDK 的类型化列表并记录结果。
3. 官方 `NacosMcpRegister` 注册服务和工具。官方 `NacosMcpGatewayToolsInitializer.initializeTools` 载入工具，`NacosMcpGatewayToolsWatcher.handleChange` 更新共享目录，`NacosMcpGatewayToolCallback.handleMcpStreamProtocol` 创建下游 SDK 客户端、初始化、调用并关闭 → 目标 Server 的 `Tools.queryResult` 或 `Tools.queryCustomer`。

Alibaba Gateway 1.1.2.3 的 `McpGatewayToolManager` 用于操作共享目录，SDK 默认 `tools/list` 读取该目录。此版本缺少身份维度的列表与调用拦截接口。Demo 采用 SDK 的 `McpStreamableServerTransportProvider` 和会话工厂包装，对已解码的消息做授权并保留默认会话、工具注册和路由。升级 SDK 时需重新验证该包装。另一种方案是在协议边界加类型化代理，代价是多一层 MCP 会话。全局工具启停继续用于注册目录管理。

## 本地验证

在 Java 17.0.12 / Maven 3.9.16 下完成五模块打包。测试机无可用 Docker CLI，使用 Nacos 3.1.0 官方单机发行包完成联调，Docker Compose 启动路径尚未实测。

| 验收项 | 实测结果 |
| --- | --- |
| 独立业务进程与自动注册 | 8081 和 8082 分别启动。Nacos 控制台 API 返回两个服务及各自的工具定义 |
| Gateway 聚合与 SDK 连接 | 加载两个工具。SDK 从 8080 完成初始化并协商 MCP 2025-06-18 |
| 三种身份 | 研发和客户各列出并调用一个工具，管理员列出并调用两个工具 |
| 拒绝 | 无效令牌及缺少有效内部凭据的直连返回 HTTP 401。手写跨部门调用返回 JSON-RPC `-32001`，伪造身份头无效，拿其他身份的会话 ID 返回 HTTP 404 |
| 业务执行 | 两个业务进程均记录了 `id=demo-001` 的执行日志。客户服务无越权测试 ID 的执行记录 |

停止研发模拟进程后，再次调用研发工具返回官方 Gateway 的无可用实例错误文本，Mercury 记录了 `outcome=failed`。该版本可能给错误文本附带 `isError=false`，Demo 保留原响应并在审计中标记失败。当前白名单只覆盖两个示例工具。
