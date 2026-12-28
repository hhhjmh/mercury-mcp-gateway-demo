# 架构与边界

```text
MCP Client → Gateway :8080/mcp → Java :18086 或 Python :18088
                 │                  │
                 ├──── Nacos ────────┘
                 ├──── LOCAL YAML + 本地日志
                 └──── ADMIN HTTP → Admin :19090 → H2
```

1. Starter 注册工具和实例。Gateway 的 ToolCatalog 按命名空间动态扫描，默认间隔 3 秒。Nacos 提供技术定义和健康实例，业务开关独立保存。资产键由环境、命名空间、服务和原工具名组成。
2. Gateway 直接处理 Bearer Token。DemoIdentitySource 仅供回环演示，真实身份源替换 IdentitySource。官方 MCP 会话绑定用户和应用。每次列目录与调用均重新读取有效策略，默认拒绝。
3. Gateway 复用官方 SDK 和 Nacos 健康选址，在初始化前后复核目标。当前仅允许健康回环实例。每次调用最多派发一次，派发后超时不能据此断言业务未执行。
4. Gateway 使用短时签名上下文传递身份。受保护工具由 Starter 验签、校验参数并调用业务数据权限。只把公钥分发给业务服务。显式公开工具只用于无敏感数据的示例，经过 Gateway 仍要授权。
5. LOCAL 写入文件。ADMIN 通过受控内部接口保存终态或拒绝事件，H2 仅由 Admin 打开。调用日志不含请求正文、结果正文或 Token。记录使用合成主体标识，写入失败会告警，不重试业务，也不保证故障期间日志零丢失。

## 权限来源

| 模式 | 行为 |
|---|---|
| LOCAL | 读取 [示例 YAML](../mcp-gateway/src/main/resources/mercury-permissions.yml) 或外部文件 |
| ADMIN | 从 Admin 拉取当前策略，按 ETag 复用未变更快照 |
| XINGYUN | 星云即 Apollo。仅保留 PermissionProvider 扩展点，选择后明确拒绝启动，未实现真实对接 |

没有额外 APOLLO 模式。旧模拟 XINGYUN 需要显式改为 LOCAL。旧曝光与上架状态合并时，仅在二者原先均为真且已核对授权时保留上架。删除旧 exposure 字段，保留 schemaVersion 2。V1 配置不再自动迁移。

## 常用配置

| 环境变量 | 用法 |
|---|---|
| MERCURY_MCP_PERMISSION_MODE | 平台脚本传入 LOCAL 或 ADMIN |
| MERCURY_PERMISSIONS_FILE | 指向外部 YAML，修改时递增 version 并原子替换文件 |
| MERCURY_NACOS_ADDR、MERCURY_NAMESPACE、MERCURY_MCP_ENVIRONMENT | 网关默认 127.0.0.1:8848、public、local。业务端需要匹配对应注册及验签参数 |
| MERCURY_POLICY_REFRESH_MS | 默认 1000 毫秒。权限以网关加载后为准 |
| MERCURY_POLICY_MAX_STALE_MS | 默认 300000 毫秒。来源失联时最多沿用上次有效快照至此期限或绝对有效期中较早者，过期拒绝 |
| MERCURY_POLICY_MIN_VERSION | 默认 1。手动配置可约束重启后的最低策略版本 |
| MERCURY_CALL_LOG | LOCAL 文件，默认 logs/calls.jsonl |
| MERCURY_ADMIN_DB_URL | Admin H2 文件 URL，默认指向 data/mercury-lite |
| MERCURY_GATEWAY_PRIVATE_KEY、MERCURY_GATEWAY_PUBLIC_KEY | 分别为 Gateway 私钥和 Server 公钥的 PEM 文件路径。使用自有私钥时须自行分发对应公钥 |
| MERCURY_ADMIN_TOKEN | 单管理员凭据，勿用演示业务 Token |
| MERCURY_ADMIN_PULL_KEY、MERCURY_CATALOG_KEY | ADMIN 的内部拉取及审计写入凭据、目录查询凭据。脚本为本次进程对自动生成两个独立值。手动部署时双方需分别匹配 |

首次保存后策略版本递增。相同版本不同内容、旧版本、未知工具授权、冲突标识和超限策略都会被拒绝。技术目录暂时离线不会抹掉既有授权。复用旧服务和工具名之前，应先下架并撤销原授权。

本机示例不含真实 IAM、跨主机路由、持久投递或高可用设施。
