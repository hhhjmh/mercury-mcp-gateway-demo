# Python MCP Server 互通 POC

M4 已迁移为 Starter 消费方。服务名 mercury-python-demo，默认端口 18084，第二实例 18085。两个公开合成工具继续用于 M1 回归。以下运行步骤均留到 M7，状态 NOT_RUN。使用全新隔离的 Nacos、H2 和 v2 策略，不要复用未确认的历史治理数据。

## 安装和管理

在仓库根目录使用 Python 3.10.9。先按 [Starter 构建说明](../mercury-mcp-server-python-starter/README.md)生成 Wheel。使用新的虚拟环境，避免改写原 M1 环境。

```powershell
python -m venv .demo-runtime/python-m4
$python = (Resolve-Path .demo-runtime/python-m4/Scripts/python.exe).Path
& $python -m pip install .\mercury-mcp-server-python-starter\dist\mercury_mcp_server-0.1.0-py3-none-any.whl './python-mcp-server-poc[test]'
& $python -m pip check
.\python-demo.ps1 start -Python $python
.\python-demo.ps1 status
.\python-demo.ps1 start -Python $python -Port 18085
.\python-demo.ps1 stop -Port 18085
.\python-demo.ps1 stop
```

若默认 `.demo-runtime/venv` 已安装同版本 Wheel，原有 `.\python-demo.ps1 start` 仍可用。手动启动命令为 `& $python -X utf8 python-mcp-server-poc/src/server.py --port 18084 --namespace public`，Ctrl+C 停止。仅 POC 子进程为本机 gRPC 补充代理例外。脚本启动的实例用 `.\python-demo.ps1 stop` 正常注销。使用默认虚拟环境时，双实例测试可另用 `.\python-demo.ps1 start -Port 18085` 和 `.\python-demo.ps1 stop -Port 18085`。脚本 status 只检查托管进程，实际注册和健康以 Gateway 管理接口为准。日志在 `.demo-runtime/python-<端口>.err`、`.log`。

## 接入和调用

1. Starter 通过官方 MCP SDK 在回环地址的 `/mcp` 提供无状态 Streamable HTTP。启动后读取 `list_tools()`，把输入定义、描述和输出 Schema 写入 Nacos MCP 定义。Nacos Naming SDK 通过 gRPC 登记临时实例，正常关闭时单独注销。多实例使用同一份定义，请保持代码一致。
2. 在 Admin 的服务和工具目录刷新，确认 `mercury-python-demo` 下有两个工具。ADMIN 模式需要保存草稿并发布。将两个工具上架并打开曝光，分别增加应用为 `mercury-demo`、主体类型为 ROLE、主体标识为 `mcp-admin` 的启用规则，保留两个 Java 示例的原有规则。XINGYUN 模式可把下方条目分别合并到外部 v2 YAML 的 `assets` 和 `grants` 数组并递增版本。未授权前不应看到 Python 工具。
3. 用 `java -jar mcp-client-demo/target/mcp-client-demo-0.1.0-SNAPSHOT.jar admin-token` 经入口调用四个工具。只调用一个可追加 `mercury-python-demo_tools_queryOrder sample-01 orderId`。按 Python 日志的 requestId、tool、dispatched、result 核对调用次数。用 `.\m1-checks.ps1 -Live` 验证三个服务、四个工具的路由，要求管理员仅对这四个工具有权限。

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

服务代码只保留业务模型、工具和启动参数。M1 的注册、注销、输出扩展、严格输入、错误映射及日志统一到 [Starter](../mercury-mcp-server-python-starter/README.md)。SDK 版本与 M1 对齐。同名旧定义缺少新的严格 Schema 时会拒绝登记，先用独立空环境或明确迁移新版本。历史 M1 中人工改写 Schema 的试验须隔离，不能通过重启覆盖不兼容定义。M7 执行 `.\m4-checks.ps1` 包含 POC 回归用例。
