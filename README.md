# Mercury MCP V2.0 · 轻量开发示例

用 Java 或 Python 实现一个订单工具，注册到 Nacos，由同一个 Gateway 提供身份认证、工具发现、授权和调用。两种服务可以独立运行，也可以共存。示例只使用本机合成数据。

| 想做什么 | 入口 |
|---|---|
| 只开发一个工具，不启动平台 | [Java 订单](examples/order-mcp-server/README.md) · [Python 订单](examples/order-mcp-server-python/README.md) |
| 理解网关、权限和签名 | [架构及配置](docs/ARCHITECTURE.md) |
| 登录权限中心 | [管理员指南](docs/ADMIN_GUIDE.md) |
| 检查实际验证范围 | [定向验证记录](docs/ACCEPTANCE.md) |

## 首次构建

以下 PowerShell 7.4+ 命令在仓库根目录运行。需要 JDK 17、Maven 3.9。ADMIN 构建界面需要 Node 22 和 npm。开发 Python 订单服务需要 Python 3.10+。

先用 `java -version` 和 `mvn -v` 确认命令可用且 Maven 使用 JDK 17。如果只有 IDEA 内置 Maven，把其 Maven 的 bin 目录加入当前终端 PATH，再运行下面的命令。

```powershell
# 仅 LOCAL 可省略前两行。前端 dist 由 Maven 打入 admin-server.jar
npm --prefix admin-web ci
npm --prefix admin-web run build
mvn -DskipTests clean install
mvn -f examples/order-mcp-server/pom.xml clean package
```

准备本机 Nacos 3.1.0，默认使用 public、8848 和 9848，控制台端口避开 8080。已有 Nacos 可以直接复用。没有时可以使用本仓库的本地演示配置，运行 `docker compose up -d nacos`。请勿将无认证的演示注册中心对外开放。

## 快速跑通 LOCAL

```powershell
./scripts/start.ps1 -Mode LOCAL
./scripts/status.ps1
```

脚本只管理平台进程。首次运行生成本机演示签名密钥对，保存在 Git 忽略的 `.demo-runtime/platform/`。查看该目录下的日志确认启动完成。使用另一终端启动 Java 订单服务，或者按 [Python 指南](examples/order-mcp-server-python/README.md) 启动 Python 服务。

```powershell
$env:MERCURY_GATEWAY_PUBLIC_KEY = (Resolve-Path .demo-runtime/platform/public.pem).Path
java -jar examples/order-mcp-server/target/order-mcp-server-1.0.0.jar
```

等服务注册和目录刷新后，在根目录的新终端调用。

```powershell
$client = 'examples/mcp-client-demo/target/mcp-client-demo-0.1.0-SNAPSHOT.jar'
java -jar $client order-user-token
java -jar $client order-user-token mercury-orders_tools_queryOrder DEMO-1
java -jar $client order-user-token mercury-orders-python_tools_queryOrder DEMO-1
```

只执行已经启动的服务对应命令。`DEMO-1` 返回 SHIPPED，`DEMO-2` 应返回 ACCESS_DENIED。默认 YAML 只授权两个示例的 queryOrder。新工具默认不可见。LOCAL 调用记录位于 `logs/calls.jsonl`，无需 Admin 或数据库。

## 改用 ADMIN

先等待请求完成并停止平台，再启动 ADMIN。两个模式的权限互相独立。业务服务可以继续运行。

```powershell
./scripts/stop.ps1
$env:MERCURY_ADMIN_TOKEN = Read-Host '设置本机独立管理令牌' -MaskInput
./scripts/start.ps1 -Mode ADMIN
Remove-Item Env:MERCURY_ADMIN_TOKEN
```

打开 [权限中心](http://127.0.0.1:19090/)，输入刚设置的令牌。同步服务目录、上架 queryOrder，再为应用 `order-demo` 的部门 `orders` 授权。等待“已生效”后重复客户端调用。Admin 使用嵌入式 H2，自动执行 [建表脚本](sql/h2-init.sql)。首次启动没有预置授权。

## 退出

业务示例在各自终端按 Ctrl+C，平台使用 `./scripts/stop.ps1`。脚本校验进程号和启动时间后结束本次管理的 JVM，先结束在途请求。脚本不停止外部 Nacos。若自行用 Compose 启动，按需运行 `docker compose stop nacos`。

历史工程、专项验收脚本与旧说明可从本次轻量化提交的父版本 `fe6a6a9` 查阅。`docs/evidence/` 中的历史证据不参与构建或日常回归。
