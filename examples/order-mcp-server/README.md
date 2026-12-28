# Java 订单工具

本目录是独立 Maven 工程，使用 JDK 17、Spring Boot 3.5.10 和一个 Mercury Starter。首次由提供方在仓库根目录执行 `mvn -pl mercury-mcp-server-spring-boot-starter -am -DskipTests install`，把父 POM、公共模型及 Starter 安装到本地 Maven 仓库。此后可复制本目录单独开发。

以下示例在仓库根目录运行。

```powershell
mvn -f examples/order-mcp-server/pom.xml clean package
$orders = 'examples/order-mcp-server/target/order-mcp-server-1.0.0.jar'
# 只调试合成数据，不注册也不依赖 Gateway
java -jar $orders --spring.profiles.active=local-simulation --spring.ai.alibaba.mcp.nacos.register.enabled=false
```

使用 MCP Client 直连 http://127.0.0.1:18086/mcp ，调用 `queryOrder` 并传入 `{"orderId":"DEMO-1"}`。模拟身份固定为 order-demo，只允许本机回环和关闭注册。测试后按 Ctrl+C。

## 通过平台

先按 [快速开始](../../README.md) 启动 Nacos 和 Gateway，再从同一项目根目录单独打开 PowerShell。

```powershell
$env:MERCURY_GATEWAY_PUBLIC_KEY = (Resolve-Path .demo-runtime/platform/public.pem).Path
java -jar examples/order-mcp-server/target/order-mcp-server-1.0.0.jar
```

Gateway 工具全名为 `mercury-orders_tools_queryOrder`。模拟模式不能用于注册。ADMIN 需先上架并授权。LOCAL 默认 YAML 已包含示例授权。客户端通过 8080 入口传入 order-user-token，DEMO-1 成功，DEMO-2 被业务规则拒绝。

## 改为自己的业务

1. 在 [application.yml](src/main/resources/application.yml) 中修改服务名、端口及注册信息。
2. 在 [OrderTools](src/main/java/example/orders/OrderTools.java) 中用 `@Tool` 声明方法及参数。业务逻辑返回结构化结果。
3. 在 [OrderApplication](src/main/java/example/orders/OrderApplication.java) 中实现 `DataAccessPolicy`，根据可信身份限制数据范围。默认拒绝未覆盖的受保护工具。
4. 使用独立服务名重新注册，并单独配置上架与授权。不要把模拟身份或 Gateway 私钥复制到业务服务。
