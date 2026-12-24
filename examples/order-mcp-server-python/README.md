# 独立订单服务 · Python

本目录可单独复制。要求 Python 3.10 以上，M4 使用 CPython 3.10.9。工程只依赖已安装的 Mercury Starter 及直接使用的 Pydantic。无需 Demo 路径或 PYTHONPATH。默认服务 mercury-orders-python，监听 127.0.0.1:18088，路径 /mcp。运行场景均为 NOT_RUN，留到 M7。

## 安装

先取得平台提供的 Starter Wheel。以下命令从本示例目录执行，示例中 Wheel 放在当前目录。发布到企业内部索引后，可通过配置好的索引直接安装本工程。

```powershell
python -m venv .venv
$py = (Resolve-Path .venv/Scripts/python.exe).Path
& $py -m pip install .\mercury_mcp_server-0.1.0-py3-none-any.whl .
& $py -m pip check
& $py -I -c "import mercury_mcp, order_server; print(mercury_mcp.__file__, order_server.__file__)"
```

安装后从任意工作目录运行 `& $py -I -m order_server`，也可使用安装生成的 `mercury-orders-python` 命令。模块导入不会创建或启动服务。

## 本机合成数据

```powershell
& $py -I -m order_server --simulate --no-nacos
```

模拟模式只允许 local、回环地址、关闭注册。固定可信应用为 order-demo。不可用于真实数据。通过官方 MCP 客户端连接 `http://127.0.0.1:18088/mcp`。

| 工具 | arguments | 预期 |
|---|---|---|
| queryOrder | `{"orderId":"DEMO-1"}` | `{"orderId":"DEMO-1","status":"SHIPPED","source":"mercury-orders-python"}` |
| queryOrder | `{"orderId":"DEMO-2"}` | ACCESS_DENIED |
| queryOrder | `{"orderId":1}` | INVALID_ARGUMENT |
| describeStatus | `{"query":{"language":"zh"}}` | `{"code":"SHIPPED","label":"已发货"}` |

Ctrl+C 正常停止。无 `--simulate` 时即使传入自报身份，受保护的 queryOrder 也应返回 UNAUTHENTICATED。服务端按 requestId 记录分类、派发状态和耗时，不记录订单内容。

## 接入 Gateway

在独立 Nacos 3.1.0 已就绪的环境启动，保留正常模式，禁止模拟身份。

```powershell
& $py -I -m order_server --server-addr 127.0.0.1:8848 --namespace public
```

若使用代理，请在服务进程启动环境把 Nacos 主机加入 no_grpc_proxy。监听地址可通过 `--host` 调整，实际对外登记 IP 使用 `--register-host`，第二实例可指定 `--port 18089`。不要同时启动占用相同端口的进程。

在 Nacos 核对 `mercury-orders-python::1.0.0` 和两个定义。默认不会通过 Gateway 向客户端开放。管理员在 ADMIN 草稿或 XINGYUN v2 配置声明 local、public、mercury-orders-python、describeStatus 四维键，发布并开启曝光，按应用和主体明确授权。示例入口使用 mercury-demo、ROLE、mcp-admin。客户端经入口调用 `mercury-orders-python_tools_describeStatus`。缺少健康实例、策略或主体授权时不可调用。

业务数据规则见 `src/order_server.py` 的 order_scope。真实接入需给 create_server 提供 verifier，核验调用服务和上下文后返回 TrustedCaller。不能为避免身份拒绝把 queryOrder 改为公开。若注册冲突，先检查同版本旧 Schema，勿覆盖其他实例的定义。下游失败时必须核对 isError 和关联标识，Gateway 转发风险由 M5 处理。

## M5 可信调用

给本进程设置 MERCURY_GATEWAY_PUBLIC_KEY，禁用 --simulate。私钥只配置到 Gateway。按[身份契约](../../docs/V2.0_IDENTITY_CONTEXT.md)隔离部署，受保护工具缺失验证默认拒绝。订单专项使用 order-user-token 或 order-app-token，校验 DEMO-1 的 source、traceId、parentRequestId 和 DEMO-2 的 ACCESS_DENIED。功能 NOT_RUN。
