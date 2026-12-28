# Python 订单工具

本工程可以单独复制，依赖 Mercury Starter Wheel 和 Pydantic。使用 Python 3.10+。以下命令在仓库根目录执行。

```powershell
python -m venv .venv
$env:PYTHONUTF8 = '1'
$env:PIP_CACHE_DIR = Join-Path $PWD '.demo-runtime/pip-cache'
$py = (Resolve-Path .venv/Scripts/python.exe).Path
& $py -m pip wheel --no-deps ./mercury-mcp-server-python-starter -w .demo-runtime/wheels
& $py -m pip install .demo-runtime/wheels/mercury_mcp_server-0.1.0-py3-none-any.whl ./examples/order-mcp-server-python
& $py -m pip check
& $py -I -m order_server --simulate --no-nacos
```

本地调试使用回环地址和固定的 order-demo 应用。直接连接 http://127.0.0.1:18088/mcp 并调用 `queryOrder`，输入 `{"orderId":"DEMO-1"}`。DEMO-1 返回 SHIPPED，DEMO-2 返回 ACCESS_DENIED。Ctrl+C 停止。

## 通过平台

按 [快速开始](../../README.md) 启动 Nacos 和 Gateway 后，在业务终端执行。

```powershell
$env:MERCURY_GATEWAY_PUBLIC_KEY = (Resolve-Path .demo-runtime/platform/public.pem).Path
$env:no_grpc_proxy = '127.0.0.1,localhost'
& .venv/Scripts/python.exe -I -m order_server
```

默认服务名为 `mercury-orders-python`。另一个终端使用相同公钥和 `--port 18089` 可注册第二实例。ADMIN 先上架并授权，LOCAL 默认授权示例订单。通过 Gateway 调用 `mercury-orders-python_tools_queryOrder`，使用 order-user-token。

## 改为自己的业务

修改 [order_server.py](src/order_server.py) 的服务名、`@server.tool` 业务函数和 `order_scope` 数据范围。使用类型标注生成 Schema。发布新工具后重新构建安装业务包。新工具默认不开放。受保护工具必须验证 Gateway 签名，不能从业务参数读取自报身份。
