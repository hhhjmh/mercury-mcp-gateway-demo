# Mercury Python MCP Server Starter

安装名 `mercury-mcp-server`，导入名 `mercury_mcp`。最低 Python 3.10。M4 使用 Windows x64、CPython 3.10.9 构建及安装，其他版本尚未验证。M1 POC 曾在同版 Python 完成互通。M4 所有功能与联调均为 NOT_RUN，留到 M7。

## 安装与最小工具

从制品目录安装实际 Wheel，在独立业务工程内编写以下代码。

```powershell
python -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install .\mercury_mcp_server-0.1.0-py3-none-any.whl
& $py -m pip check
```

```python
from mercury_mcp import MercuryMCP

server = MercuryMCP(name="team-status", port=18089)

@server.tool(description="查询合成任务状态", public=True)
async def queryStatus(taskId: str) -> str:
    return "READY"

if __name__ == "__main__":
    server.run()
```

只在非敏感工具上声明 `public=True`。生产工具省略此参数并配置以下两个扩展。业务工程使用 Pydantic 时也应在自己的 pyproject 声明该依赖。普通函数和 async 函数均可用，必须声明具名参数类型及返回类型。可选参数写成 `note: str | None = None`。嵌套对象和结构化返回推荐 Pydantic BaseModel。启动前声明全部工具，禁止重名或网关分隔符歧义。

## 配置

构造器显式关键字优先于表中默认值。Starter 不读取外部 YAML、dotenv 或隐式业务环境变量。应用可自行解析命令行或环境变量并传值。凭证由部署方提供，禁止写进工具参数和描述。

| 参数 | 默认值与约束 |
|---|---|
| name、port | 必填，稳定注册名及 1–65535 整数端口。服务与工具只用字母、数字、点、下划线和连字符，禁止 `_tools_` 和边界重叠 |
| host、register_host | 监听 IPv4 默认 127.0.0.1，注册地址默认随监听地址。Demo 禁止非回环监听。登记端口使用监听端口 |
| version、endpoint | 1.0.0、/mcp。下游采用无状态 Streamable HTTP |
| environment、namespace、group | local、public、DEFAULT_GROUP。环境通过独立注册中心或命名空间隔离，Gateway 和策略必须同域 |
| server_addr、nacos_enabled | 127.0.0.1:8848、True。单个 Nacos 地址，需连通服务端及 gRPC 端口。False 完全跳过登记 |
| gateway_service_id | mercury-gateway，仅匹配已核验的调用服务 |
| verifier、data_access | 缺省均拒绝受保护工具。支持返回值或可等待对象，扩展内不要阻塞事件循环 |
| simulate_application | 默认无模拟。仅 local、监听回环、禁用注册且没有真实验证器时可显式设置。所有本地请求将共享固定应用，仅限合成数据 |

## 身份、数据权限与调用边界

`verifier(request, tool_name)` 收到官方 SDK RequestContext 和注册原名。由业务适配器验证来源、服务凭据、主体、完整性和时效，返回 TrustedCaller 或 None。请求参数、头和 _meta 只能作为待验证输入。禁止直接转成可信身份。

- 用户身份提供 service_id、application_id、user_id、department_id 及角色集合 roles。纯应用只提供前两项。可信 trace_id 可选。
- `data_access(context, arguments)` 在严格校验后取得独立 JSON 视图，按原工具、应用、用户和业务对象限定范围，仅显式 True 放行。业务函数声明 `context: InvocationContext` 即可接收独立不可变上下文，该参数不出现在 Schema 中。不在全局、线程或会话保存主体。
- 使用 FastMCP Tool 生成模型和 Schema，SDK Server 处理协议，StreamableHTTPSessionManager 和 FastMCP ASGI 组件处理传输。直接校验 JSON Schema 和 Pydantic 严格模型，禁用字符串预解析和多余字段。字符串返回文本，结构化结果校验后同时写入 structuredContent 和 text。
- `raise ToolFailure()` 表示 BUSINESS_ERROR，`ToolFailure(ErrorCode.DOWNSTREAM_ERROR)` 表示下游失败。工具内超时返回 TIMEOUT，未知异常及输出失败返回 INTERNAL_ERROR。其他拒绝为 INVALID_ARGUMENT、UNAUTHENTICATED、ACCESS_DENIED。调用失败时 isError 为 true，text 为含 code、requestId、traceId 的 JSON。协议解析交给 SDK。Starter 不重试业务操作。
- 日志使用 `mercury_mcp`。按 requestId 关联 phase、dispatched、主体、分类和耗时。dispatched 表示已派发，不能证明业务提交。异步取消继续向上传播，线程池内同步函数可能继续执行。业务侧应使用幂等键并核对真实执行次数。不要启用第三方请求体调试日志。

## 注册和治理

Uvicorn 监听后查询 Nacos 3.1.0 v3 Admin MCP 定义。首次 POST 创建 REF，回读确认，已有定义仅比较。不写 PUT 或 DELETE。比较版本、namespace、地址引用、协议、路径、原工具集合、描述、输入 Schema 和 invokeContext 中的 mercury.outputSchema。工具顺序及治理开关不参与比较。相同版本结构不一致会阻止注册，修改定义时由平台预先部署新版本并切换 latest，再启动相应版本的实例。未经确认的 M1 旧定义不得直接复用。

通过 Naming SDK 登记 `<name>::<version>` 临时实例，正常停止只注销本实例。运行时短暂断连依靠 SDK 重连和 redo，要求 Nacos 的持久化定义仍在。注册中心丢失定义或冷启动失败，先恢复定义和连接再重启。3.0.4 的 shutdown 错误地 await 同步 stop，适配层分别关闭 RPC、更新器、redo 和临时目录。a2a-sdk 固定 0.3.25，避免 1.x 导入冲突。

工具注册后默认关闭。管理员在 `GET /admin/mcp/tools` 核对技术目录，通过 ADMIN 或 XINGYUN v2 声明四维资产、发布、曝光及逐条应用主体授权，客户端调用 `<name>_tools_<原名>`。下游身份与业务数据权限独立生效。M5 转发尚待 M7 验证，必须保留直连对照。

## 构建与排障

在本模块根目录执行。使用独立构建环境和新的安装环境。运行依赖及开发、测试 extras 见 pyproject.toml。建议企业构建保存依赖 Wheel 缓存和环境清单。

```powershell
python -m venv .venv
$build = '.\.venv\Scripts\python.exe'
& $build -m pip install build==1.2.2.post1 setuptools==75.8.0 wheel==0.45.1 ruff==0.11.12
& $build -m build --no-isolation
python -m venv .venv-install
$py = '.\.venv-install\Scripts\python.exe'
& $py -m pip install .\dist\mercury_mcp_server-0.1.0-py3-none-any.whl
& $py -m pip check
& $py -I -c "import mercury_mcp; print(mercury_mcp.__file__)"
```

内部发布时由制品负责人审核 Wheel、sdist、摘要和依赖，上传至内部 Python 仓库。业务方配置受信任的内部索引后按 `mercury-mcp-server==0.1.0` 安装。本阶段未上传。纯 Python Wheel 仍需目标系统支持 grpcio、pydantic-core 等依赖。

| 现象 | 核对项 |
|---|---|
| 注册失败 | 检查隔离 Nacos 配置、HTTP 和 gRPC 连通性、同版本定义及可达 IP。使用代理时只在服务启动环境中把 Nacos 主机加入 no_grpc_proxy。Starter 不修改宿主代理。当前适配面向 M1 本地无认证隔离环境 |
| Gateway 不可见 | 检查命名空间、技术健康、业务发布、曝光及应用和主体授权 |
| UNAUTHENTICATED | 确认已配置公钥或验证器。禁止把真实业务改为公开。先用订单示例的本地模拟复验 |
| INVALID_ARGUMENT | 数字字符串、JSON 字符串冒充对象、缺字段或额外字段均可能被拒绝 |
| INTERNAL_ERROR | 用 requestId 和 phase 区分执行、转换与输出失败，不自动重放 |

M7 从 Mercury 仓库根目录执行 `.\m4-checks.ps1`，真实层使用 `.\m4-checks.ps1 -Live`，详细前置条件见仓库 README 的 M4 部分。不要在业务环境运行故障场景。

## M5 可信调用

将公钥文件 Path 传给 MercuryMCP 的 gateway_public_key，与自定义 verifier 二选一。仅回环监听。私钥只配置到 Gateway。按[身份契约](../docs/V2.0_IDENTITY_CONTEXT.md)隔离部署，受保护工具缺失验证默认拒绝。订单专项使用 order-user-token 或 order-app-token，校验 DEMO-1 的 source、traceId、parentRequestId 和 DEMO-2 的 ACCESS_DENIED。功能 NOT_RUN。

### M7-B 并发首发与故障恢复

同机同账户、共用主目录的本地部署，首次未读到服务时，Starter 用 `~/.mercury-mcp/definitions` 下的操作系统文件锁串行确认定义。首次创建需该目录可写。拿锁后再次检查，已存在的定义只校验。锁文件名按注册中心地址、命名空间和服务名计算，关闭句柄自动解锁，运行期间不要删除文件。POST 后若详情尚不可见，只对缺失的 GET 做至多五次退避重读，不重复写入。版本或 Schema 冲突仍阻止登记。

Nacos 3.1.0 实测允许两个并发首次创建生成同名不同 ID。跨主机、账户、不同容器主目录或注册中心地址别名时，本地锁无法协调。多副本上线请先由单一部署方预发布唯一定义并核对名称、ID、版本及 Schema，再扩容。如果已经重复，保留现场由管理方消解冲突后再部署，网关关闭冲突路由。M1 旧 POC 输入没有禁止额外属性，新版需显式换版，见 [M7-B 记录](../docs/V2.0_M7_B_ACCEPTANCE.md)。

SDK 3.0.4 在 gRPC 流断开时可能留下发送任务。本版本仅为自己创建的 RPC 客户端绑定流结束清理，保留 SDK 的连接、推送与 redo。升级 nacos-sdk-python 或 grpcio 时需重验 startup、watcher、sender、同步 stop 及断线和恢复。注册中心不可达时停止服务无法确认注销，进程会报告清理失败并非零退出。恢复后核对实例集合再重启。定义丢失须重新部署。
