# Mercury Python Starter

快速接入见 [独立 Python 订单工程](../examples/order-mcp-server-python/README.md)。提供 `mercury-mcp-server` Wheel，导入名为 `mercury_mcp`。使用官方 MCP Python SDK 和 Nacos Python SDK。

```python
from pathlib import Path
from mercury_mcp import MercuryMCP

def scope(context, arguments):
    return (context.application_id == "order-demo"
            and context.tool_name == "queryOrder"
            and arguments.get("orderId") == "DEMO-1")

def create_server(public_key: Path):
    server = MercuryMCP(name="team-orders", port=18088,
                        gateway_public_key=public_key, data_access=scope)

    @server.tool(description="查询演示订单")
    def queryOrder(orderId: str) -> str:
        return "SHIPPED"

    return server
```

程序入口调用 `create_server(public_key).run()`。公钥使用平台分发的 PEM 文件路径。完整示例还展示了 Pydantic 结构化结果。受保护工具默认拒绝未经验证的调用。模拟应用仅限回环地址、关闭注册的开发模式。

配置见 [ServerConfig](src/mercury_mcp/config.py)。注册由 [registry.py](src/mercury_mcp/registry.py) 负责，同服务多实例需保持版本和工具定义一致。变更定义时请确认不会覆盖其他业务的服务。

[平台配置与信任边界](../docs/ARCHITECTURE.md)
