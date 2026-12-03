# POC-03 Mercury Tool 权限策略动态更新

**结论 PASS。** 2026-12-03 在本机完成 A–E 和应用级限制补充验证。Gateway PID `19516`、测试 MCP Client PID `15992` 及三种身份的 `Mcp-Session-Id` 在 A–E 期间均未变化。测试前启动了新构建的 Gateway，得到三个会话后才开始发布策略。两项 Nacos 工具启用状态、Gateway 注册状态和状态变更时间在测试前后保持一致。

环境为 Java 17.0.12、Spring AI Alibaba MCP Gateway 1.1.2.3、MCP Java SDK 0.17.0 和 Nacos 3.1.0。测试经过 `127.0.0.1:8080/mcp`，实际下游为研发与客户 MCP Server。热更新验收使用同一个 Streamable HTTP 测试客户端进程持有三个会话，发布后再独立用 Demo 的官方 Java SDK 客户端做连通性复测。

## 权限模型与初始配置

每次请求的有效权限取**用户白名单、应用白名单和 Gateway 工具可用状态**的交集。当前 Demo 的三个测试令牌都属于同一个本地应用。入口根据令牌得到身份，覆盖客户端提交的内部身份头，Gateway 再校验共享密钥及会话归属。应用白名单作用于本地应用内的工具调用，`admin-token` 的管理接口角色仍由现有管理员身份校验决定。

初始策略如下。配置使用短工具名，网关比较官方聚合后的完整工具名。

```yaml
version: 1
publishedAt: "2026-12-03T00:00:00Z"
applicationGrants: [queryResult, queryCustomer]
grants:
  research: [queryResult]
  customer: [queryCustomer]
  admin: [queryResult, queryCustomer]
```

启动前将示例 YAML 复制到可写位置，并用 `MERCURY_PERMISSIONS_FILE` 指向其绝对路径。模拟 Admin 每次填写递增版本和 ISO-8601 发布时间，写入同目录临时文件，再原子替换目标 YAML。Gateway 约每 100 ms 检查一次，使用完整校验后的不可变快照原子替换当前版本。未指定外部路径时加载随包示例。指定了外部路径但启动时没有有效策略，Gateway 启动失败。运行中读取或校验失败会保留最近一次有效快照。

## 场景结果与对账

| 场景 | tools/list 实测 | tools/call 及下游对账 | 结论 |
| --- | --- | --- | --- |
| A 初始 | 研发仅 `queryResult`，客户仅 `queryCustomer`，管理员见两个 | 各自授权调用成功。跨部门调用和客户身份伪造管理员 Header 均返回 `-32001` | PASS |
| B 撤销研发权限 | v2 加载后，研发会话的列表为空 | 研发指定旧工具名返回 `-32001`，研发业务日志无 `poc03-28abca9d-B-denied`。管理员发布前后都成功调用研发工具 | PASS |
| C 增加客户权限 | v3 加载后，客户原会话显示两个工具 | 发布前客户调用研发返回 `-32001`，发布后研发服务收到 `poc03-28abca9d-C-after` 并成功返回 | PASS |
| D 并发撤销客户权限 | v4 加载后，客户只看到 `queryResult` | 三个新 `queryCustomer` 请求均返回 `-32001`，客户日志无这三个入参。此前已获准的 `poc03-28abca9d-D-inflight` 在释放后完成 | PASS |
| E Admin 不可用、无效策略与恢复 | 文件不可读、v5 含未知工具、回放旧 v3 时均保持 v4。v6 恢复初始列表 | 故障期间原有允许调用仍成功，已撤权调用仍拒绝。v6 加载后，研发和客户原有调用均恢复 | PASS |
| 应用级限制 | v7 仅允许应用使用 `queryCustomer`，管理员列表也只显示客户工具。v8 恢复两个工具 | 管理员用户白名单仍有研发权限，v7 的直接研发调用仍被拒绝，v8 恢复成功 | PASS |

本轮全部 12 个拒绝请求使用了唯一业务入参，最终逐一确认未出现在任一下游业务日志中。典型 Gateway 审计如下。

```text
identity=research operation=tools/call tool=mercury-research_tools_queryResult outcome=denied policyVersion=2
identity=customer operation=tools/call tool=mercury-customer_tools_queryCustomer outcome=denied policyVersion=4
identity=customer operation=tools/call tool=mercury-customer_tools_queryCustomer outcome=success policyVersion=3
```

D 使用临时本机夹具，在客户 MCP Server 的第一个下游 POST 处暂停一个已经通过 Gateway 校验的请求。夹具记录了请求到达后才发布撤权策略。v4 加载后，新的请求由 v4 拦截，然后才释放此前获准的请求。该场景验证的是 **Gateway 授权准入边界**。夹具暂停的是下游 HTTP 流程。客户业务方法在释放后于 09:01:34.280 执行，晚于 v4 生效。该请求在生效前已经通过 Gateway 的 v3 授权。每次调用独立读取一个版本，已通过校验的请求可以继续。本轮结束后已恢复普通客户 Server。

## 策略版本与生效时间

时间均为 2026-12-03 香港时间。发布时刻取模拟 Admin 写入 YAML 的 `publishedAt`，加载时刻由 Gateway 在快照替换后记录。原子替换与 YAML 内的发布时间在本次测量中最多相差约 1.5 ms。

| 版本 | 发布 | Gateway 加载 | 发布到生效 | 变化 |
| --- | --- | --- | --- | --- |
| v1 | 09:01:08.722 | 09:01:28.775 | 20,052.5 ms | 含首次进程启动 |
| v2 | 09:01:33.642 | 09:01:33.692 | 50.1 ms | 撤销研发用户权限 |
| v3 | 09:01:33.808 | 09:01:33.914 | 106.5 ms | 客户用户获准调用研发 |
| v4 | 09:01:34.063 | 09:01:34.135 | 71.6 ms | 撤销客户用户的客户工具 |
| v5 | 09:01:34.477 | 拒绝，保留 v4 | — | 未知工具 |
| 回放 v3 | 09:01:34.611 | 拒绝，保留 v4 | — | 非递增版本 |
| v6 | 09:01:34.745 | 09:01:34.785 | 40.1 ms | 恢复初始用户权限 |
| v7 | 09:01:34.955 | 09:01:35.008 | 53.1 ms | 应用级撤销研发工具 |
| v8 | 09:01:35.123 | 09:01:35.237 | 114.1 ms | 恢复应用权限 |

D 的下游暂停时刻为 `09:01:34.026`，第一条拒绝审计为 `09:01:34.196`。v4 发布到第一条拒绝约 132.5 ms，加载到第一条拒绝约 61.0 ms，后者包含测试客户端重新查询列表再发起调用的时间。

## 异常处理与能力边界

- 模拟 Admin 暂不可用时，Gateway 写入 `SOURCE_UNAVAILABLE retainedVersion=4`，继续按 v4 处理请求。v5 因 `UNKNOWN_TOOL` 拒绝，回放 v3 因 `NON_ADVANCING_VERSION` 拒绝。有效 v6 到达后自动同步。
- 官方 Gateway 1.1.2.3 的 `McpGatewayToolManager` 提供共享工具注册表的增删能力，`NacosMcpGatewayToolsWatcher` 监听注册元数据，OAuth 扩展用于下游连接。发布源码中未发现按 MCP 请求身份过滤工具或热加载用户策略的接口。官方保留工具注册和下游调用。Mercury 的 `PermissionPolicy` 加载版本化策略，`PermissionTransport` 基于 SDK 会话在每次列表请求和调用请求读取当前快照。 [Gateway 1.1.2.3 发布源码](https://repo.maven.apache.org/maven2/com/alibaba/cloud/ai/spring-ai-alibaba-mcp-gateway/1.1.2.3/spring-ai-alibaba-mcp-gateway-1.1.2.3-sources.jar) · [官方 Gateway 文档](https://java2ai.com/integration/1.x/mcps/nacos/nacos-gateway-mcp/)
- 客户端重新请求 `tools/list` 即可看到变化。本轮没有新增策略变化推送、分布式版本协调或多应用身份接入。保留最近有效策略没有进程内自动过期。100 ms 是文件轮询间隔，本轮数据为单机实测。
- 变更文件为网关的 `PermissionPolicy.java`、`PermissionTransport.java`、`McpGatewayApplication.java`、`application.yml` 和示例 `mercury-permissions.yml`。网关模块离线 Maven 打包通过。未修改官方依赖源码和业务工具契约。

## 后续 Mercury Admin 接入建议

1. 保持沿用不可变、带版本的快照，将文件读取端替换为经认证的策略订阅端，并由 Gateway 上报实际已加载版本及时间。
2. 在入口用可信的认证结果绑定用户与应用身份，按应用隔离策略，并给策略缓存约定明确的失效时间与拒绝策略。
3. 在多 Gateway 部署前验证发布确认、版本防回退、冷启动快照恢复及缓存过期行为。记录发布版本、各实例加载版本、调用审计和下游是否执行，分别观测发布传播和实际拒绝。
