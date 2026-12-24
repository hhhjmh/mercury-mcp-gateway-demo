# Python MCP Server 互通 POC

本例只连接本机 Nacos 3.1.0，使用合成数据。请在仓库根目录执行。使用专用 Nacos 和 H2 数据目录，避免同名演示服务互相写入。先启动原有 Java Demo，确认 Nacos、Gateway 和 Admin 就绪。

```powershell
python -m venv .demo-runtime/venv
$python = '.\.demo-runtime\venv\Scripts\python.exe'
& $python -m pip install -e './python-mcp-server-poc[test]'
& $python -m pytest -q python-mcp-server-poc
.\python-demo.ps1 start
.\python-demo.ps1 status
```

也可在前台运行 `& $python -X utf8 python-mcp-server-poc/src/server.py --port 18084 --namespace public`，按 Ctrl+C 停止。脚本启动的实例用 `.\python-demo.ps1 stop` 正常注销。双实例测试可另用 `.\python-demo.ps1 start -Port 18085` 和 `.\python-demo.ps1 stop -Port 18085`。脚本 status 只检查托管进程，实际注册和健康以 Gateway 管理接口为准。日志在 `.demo-runtime/python-<端口>.err`、`.log` 和同名子目录。

## 接入和调用

1. FastMCP 在回环地址的 `/mcp` 提供无状态 Streamable HTTP。启动后读取 `list_tools()`，把输入定义、描述和输出 Schema 写入 Nacos MCP 定义。Nacos Naming SDK 通过 gRPC 登记临时实例，正常关闭时单独注销。多实例使用同一份定义，请保持代码一致。
2. 在 Admin 的服务和工具目录刷新，确认 `mercury-python-demo` 下有两个工具。ADMIN 模式需要保存草稿并发布。将两个工具上架并打开曝光，分别增加应用为 `mercury-demo`、主体类型为 ROLE、主体标识为 `mcp-admin` 的启用规则，保留两个 Java 示例的原有规则。XINGYUN 模式可把下方条目分别合并到外部 v2 YAML 的 `assets` 和 `grants` 数组并递增版本。未授权前不应看到 Python 工具。
3. 用 `java -jar mcp-client-demo/target/mcp-client-demo-0.1.0-SNAPSHOT.jar admin-token` 经入口调用四个工具。只调用一个可追加 `mercury-python-demo_tools_queryOrder sample-01 orderId`。查看 Python 日志的 `business service=` 行。用 `.\m1-checks.ps1 -Live` 验证三个服务、四个工具的路由，要求管理员仅对这四个工具有权限。

```yaml
assets:
  - asset: {environment: local, namespace: public, serverId: mercury-python-demo, originalToolName: queryOrder}
    published: true
    exposure: true
  - asset: {environment: local, namespace: public, serverId: mercury-python-demo, originalToolName: queryResult}
    published: true
    exposure: true
grants:
  - asset: {environment: local, namespace: public, serverId: mercury-python-demo, originalToolName: queryOrder}
    application: mercury-demo
    subjectType: ROLE
    subjectId: mcp-admin
    enabled: true
  - asset: {environment: local, namespace: public, serverId: mercury-python-demo, originalToolName: queryResult}
    application: mercury-demo
    subjectType: ROLE
    subjectId: mcp-admin
    enabled: true
```

| 工具 | 必填字符串 | 返回字段 |
|---|---|---|
| queryOrder | orderId | orderId、status=SHIPPED、source=mercury-python-demo |
| queryResult | taskId | taskId、status=COMPLETED、source=mercury-python-demo |

## SDK 边界

实测 Python 3.10.9，依赖见 [pyproject.toml](pyproject.toml)。[MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) 提供业务协议和 Schema。[Nacos Python SDK 3.0.4](https://pypi.org/project/nacos-sdk-python/3.0.4/) 的 NacosAIService 提供 release_mcp_server 和 register_mcp_server_endpoint，缺少公开的对称 MCP 实例注销方法。本例用 v3 Admin API 维护 MCP 定义和 REF，用 Naming SDK 配对注册和注销。该 SDK 的 shutdown 对同步 stop 使用 await，适配器按 3.0.4 实际签名关闭 gRPC 和更新器。a2a-sdk 固定在 0.3.25 避免 1.x 消息模型导入错误。升级前重验。

本例不提供生产鉴权、治理存储或通用身份透传。不要将测试端口暴露到公网。Nacos 不可用时首次启动会失败，待其可用后再次启动。运行中断连由 SDK 重连及重注册。
