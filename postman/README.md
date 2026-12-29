# Mercury MCP 本机请求集

在项目根目录按 [快速开始](../README.md) 准备 Nacos 3.1.0，启动 LOCAL Gateway，再以同一网关公钥启动 [Java](../examples/order-mcp-server/README.md) 和 [Python](../examples/order-mcp-server-python/README.md) 订单服务。等两个服务都注册完成。本示例只用于回环地址及合成数据。

## 快速验证

在 Postman 选择 Import，选中本目录的三个 Collection v2.1 JSON 和一个 Environment JSON。选中 Mercury-MCP-Local 环境。也可以在仓库根目录直接用 Newman 6 运行，无需账号。

```powershell
$envFile = 'postman/Mercury-MCP-Local.postman_environment.json'
newman run postman/Mercury-MCP-Gateway.postman_collection.json -e $envFile
```

- **Gateway** 用于 LOCAL 双语言共存。首次可直接发送 03、04 的 DEMO-1，请核对 SHIPPED 和来源。DEMO-2 预期 ACCESS_DENIED。02 至 05 自动初始化、通知、解析 JSON 或 SSE 并关闭临时会话。01 演示逐步握手，按序执行直至 DELETE。使用 2025-06-18，协商版本和会话来自 initialize 响应。
- **Admin** 用于 ADMIN 模式。先停 LOCAL 平台，按 [管理员指南](../docs/ADMIN_GUIDE.md) 为本次测试设置新的 MERCURY_ADMIN_DB_URL 文件及独立 MERCURY_ADMIN_TOKEN，再启动 ADMIN。adminToken 只填在本地私有值中，不要共享或导出。01 仅读取，写入默认锁定。仅确认是独立空白 H2、两个服务都在线时将 writeScope 临时设为 ISOLATED_H2，依次执行 02 至 04。用例同步并上架、逐项测试 Java 四类授权和撤销，最后下架。完成后清空两个本地变量。脚本看不到 H2 路径，务必由启动者确认数据库隔离。请求自动从 view 取资产和版本，检查 status 加载进度。不要与页面流程混跑。
- **Lifecycle** 的 01 至 09 需要在相邻请求之间改变策略，不能直接整包连跑。10 用于 LOCAL，依次停 Python、重启 Python、停 Java、重启 Java，等发现状态更新后分别发送同名检查。单条示例可在上面的命令中改用 Lifecycle 文件并加 `--folder "仅 Java · 停 Python"`。

## 同会话验证

使用另一套全新 ADMIN 测试库。手动调试时在同一 Collection 按下面顺序 Send，管理操作可用 Admin API 或页面完成。用 Newman 编排时，保留 01 至 09 在**同一次运行**中，在每项前完成对应操作并等待生效。不要拆成多个无状态命令，不要重启 Gateway、清空变量或再次初始化。

| 请求 | 发送前的管理操作 | 预期 |
|---|---|---|
| 01 | 无 | 建立会话并通知初始化完成 |
| 02 | 同步目录 | 两端不可见，直调均为 -32001 |
| 03 | 上架两个 queryOrder，暂不授权 | 仍不可见，直调均为 -32001 |
| 04 | 给两个工具分别添加 order-demo / DEPARTMENT / orders 授权 | 两端均可见，核对两种订单结果 |
| 05 | 只撤销 Java 授权 | 仅 Python 可见且成功，Java 返回 -32001 |
| 06 | 恢复 Java 部门授权 | 两端均可调用 |
| 07 | 保留授权下架 Java | 仅 Python 可见且成功，Java 返回 -32002 |
| 08 | 重新上架 Java | 两端均可调用 |
| 09 | 无 | 关闭原会话并清除会话变量 |

API 前缀为 `http://127.0.0.1:19090/api/admin/`，管理请求使用独立 Bearer 令牌。同步用 `POST sync`。每次写前用 `GET view` 获取最新 `policy.version` 和对应的 `tools[].asset`。上架或下架用 `PUT tool` 发送 `{version, asset, published}`，授权和撤销分别用 `PUT grant` 和 `POST revoke` 发送 `{version, grant}`。grant 包含 asset、application、subjectType、subjectId 和 enabled。每次写后等待 `GET status` 返回的 status 满足 effective 为 true、syncResult 为 IN_SYNC、loadedVersion 等于当前策略版本。不要导出运行中的会话变量或管理令牌。

## 结果与排障

order-user-token 对应 order-demo 的 buyer、orders 部门、reader 角色。LOCAL 同时授权该部门和 order-app-token 纯应用。order-peer-token 属于 support，order-other-token 属于另一应用，order-ungranted-token 为未授权纯应用。HTTP 401 查令牌，404 查会话是否已关闭或身份改变。-32001 查授权，-32002 查上架与健康实例，409 先重读版本。不要盲目重试写请求。LOCAL 查 logs/calls.jsonl，ADMIN 查调用记录和管理操作。脚本按请求名分派断言，改名需同步更新 Collection 脚本。
