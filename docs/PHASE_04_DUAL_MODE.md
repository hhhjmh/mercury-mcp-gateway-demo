# Phase 4 · 星云 Mock 与双模式联合验收

## 身份与权限链路

1. 客户端通过 `POST /mcp` 连接 Entrance Gateway，提交本地演示 Bearer Token。
2. `XingyunMockIdentityAdapter` 在入口根据固定令牌生成 `userId`、`department`、`roles` 和 `application`。入口移除客户端提供的内部头与常见身份头，写入可信主体与内部共享密钥。
3. MCP Gateway 校验共享密钥和字段格式，并以 `(userId, application)` 绑定 MCP Session。每个 MCP HTTP 请求都校验来源和 Session 归属。
4. `PermissionTransport` 对每个 MCP 请求读取一次当前快照。应用需要匹配，并满足用户、部门或角色授权中的至少一项。未配置或隐藏的工具默认拒绝。列表和调用各自执行校验，成功、拒绝和执行失败由现有审计日志记录。
5. `ADMIN` 从 `AdminPermissionProvider` 拉取已发布配置，`XINGYUN` 从 `LocalPermissionProvider` 读取 YAML。两者通过同一个 `PermissionPolicy` 校验版本和原子替换快照。现有策略在新请求开始时生效，已经进入下游的请求继续执行。
6. Spring AI Alibaba 负责从 Nacos 发现、聚合与路由。工具生命周期仍由 Nacos 和 `ToolAdministration` 管理，权限快照独立控制工具是否可见及可调用。

## 文件清单

| 类别 | 文件 |
| --- | --- |
| 新增 | `permission-model/.../McpIdentity.java`、`entrance-gateway/.../XingyunMockIdentityAdapter.java`、本报告 |
| 入口 | `entrance-gateway/pom.xml`、`EntranceApplication.java` |
| MCP Gateway | `InternalIdentity.java`、`McpGatewayApplication.java`、`PermissionPolicy.java`、`PermissionTransport.java` |
| 验证与使用说明 | `PhaseOneChecks.java`、`PhaseTwoChecks.java`、`README.md` |

## 联合验收结果 · PASS

2026-12-09 在本机使用 Nacos 3.1.0 单实例、独立 H2 文件、两个 MCP Server、Entrance Gateway 和 MCP Gateway 实测。客户服务使用 `18082`，以避开已占用的 `8082`。Gateway 只在更换启动模式时重启，各模式内的策略更新复用原 MCP Session。用 ADMIN 发布的 v1 响应直接作为 XINGYUN 的本地 YAML 文件内容。

| 测试身份 | 授权命中方式 | 两种模式的 `tools/list` | 调用 `queryResult` | 调用 `queryCustomer` |
| --- | --- | --- | --- | --- |
| research | 应用 + 研发部门 | `queryResult` | 成功 | `-32001` |
| customer | 应用 + 指定用户 | `queryCustomer` | `-32001` | 成功 |
| admin | 应用 + `mcp-admin` 角色 | 两个工具 | 成功 | 成功 |

工具名在协议响应中包含官方 Gateway 添加的服务前缀，表内使用原工具名。测试逐项比较完整工具名称和调用结果。

### ADMIN

- 冷启动且尚无发布版本时，状态为 `ADMIN_POLICY_NOT_PUBLISHED`，列表为空，直接调用被拒绝。发布 v1 后三类身份符合对照表。
- 保存隐藏研发工具的草稿，原会话仍可列出并调用研发工具。v2 发布后原会话列表移除研发工具，按已知名称调用返回 `-32001`，客户工具仍可调用。
- v2 于香港时间 09:33:44.735 发布，09:33:44.903 由 Gateway 加载。日志相差约 168 毫秒，测试客户端在发起发布后约 344 毫秒看到版本已加载。此轮轮询间隔为 300 毫秒。
- 停止 Admin 后，Gateway 报 `ADMIN_UNAVAILABLE` 并保留 v2。原会话仍能调用客户工具，隐藏的研发工具仍被拒绝。

### XINGYUN

- Admin 保持停止，Gateway 直接加载本地 v1 启动。列表与允许、拒绝结果和 ADMIN v1 完全一致。
- 写入不支持的 schema 后，Gateway 报 `UNSUPPORTED_SCHEMA` 并保留 v1。原授权仍有效，原越权仍被拒绝。
- 写入合法 v2 后，原会话即时使用新的曝光规则，旧工具名直调返回 `-32001`。v3 省略客户工具授权后，Nacos 仍显示该工具已启用，MCP 列表不展示且管理员直接调用同样返回 `-32001`。v4 恢复策略，列表和调用复原。

### 安全与实际链路

| 验证 | 实际结果 |
| --- | --- |
| 伪造内部用户、部门、角色、应用、内部密钥及常见身份头 | 两种模式均按可信令牌身份处理。伪造后研发用户仍可使用研发工具，直接调用客户工具仍得到 `-32001` |
| 跨用户、跨应用复用已有 MCP Session | 两种模式均返回 HTTP 404 |
| 无效 Bearer Token 或直接连接内部 Gateway 并提供错误密钥 | 两种模式均返回 HTTP 401 |
| 实际 Nacos 注册及生命周期 | `public` 命名空间查到两个 Server 与对应工具。下架研发工具后 Nacos 为 `enabled=false`，原会话列表移除，直调返回 `-32002`，客户调用继续成功。上架后为 `enabled=true`，原会话恢复列表和调用 |
| 审计与业务日志对账 | 16 个允许调用的唯一标记出现在目标业务服务日志，13 个拒绝调用的标记均未出现在任何业务服务日志。两种模式的 Gateway 都记录了成功和拒绝及所用策略版本 |
| 官方 Java MCP Client | 通过 `127.0.0.1:8080/mcp` 初始化，协议版本 `2025-06-18`。列出两个工具并成功调用，分别得到研发 `status=COMPLETED` 与客户 `name=DEMO-CUSTOMER` |
| 定向测试 | 离线 Maven 构建通过，`PHASE_1_CHECKS PASS`、`PHASE_2_CHECKS PASS`、`PHASE 4 E2E PASS`。Phase 1 定向检查还覆盖了下游执行失败审计 |

## 演示边界

固定令牌、内部共享密钥和回环监听适用于本地演示。真实身份源接入可替换入口适配器，按可信身份源提供同样的四类属性。权限模式在启动时选择，策略可在运行中刷新。ADMIN 快照存于 Gateway 进程内，Admin 离线期间若 Gateway 冷启动，工具访问继续默认拒绝，直到获取有效的发布版本。
