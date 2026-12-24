# 独立订单 MCP Server

本目录可整个复制到其他工作区。使用 JDK 17、Maven 3.9.x、Spring Boot 3.5.10 公共父 POM 和一个 Starter 依赖。无需根 reactor、相对源码路径或 Gateway、Admin 工程。示例只处理合成数据。M3 仅构建，以下运行场景均为 NOT_RUN，留到 M7。

## 获取制品和打包

首次本地开发时，由提供方在 Mercury 仓库根目录执行一次下列命令。

```powershell
mvn -pl mercury-mcp-server-spring-boot-starter -am -DskipTests install
```

将本目录复制到独立位置，使用相同 Maven 本地仓库。在独立目录执行下列命令。

```powershell
mvn -DskipTests package
```

后续由平台团队将父 POM、permission-model 和 Starter 以一致版本发布到内部 Maven 仓库。消费方在 Maven settings 配置授权仓库并改用发布版本，无需本地安装。M3 未发布远程制品。

## 本地模拟

```powershell
java -jar target/order-mcp-server-1.0.0.jar --spring.profiles.active=local-simulation --spring.ai.alibaba.mcp.nacos.register.enabled=false
```

仅限本地回环，关闭注册。通过官方 MCP Client 连接 `http://127.0.0.1:18086/mcp`。模拟器把所有请求固定为 `order-demo` 应用，不能用于真实认证。直接调用 `queryOrder`，传 `{"orderId":"DEMO-1"}` 应返回 SHIPPED，换成 DEMO-2 应返回 ACCESS_DENIED。`describeStatus` 是无敏感数据的公开工具，传 `{"query":{"language":"zh"}}`。测试后正常关闭进程。

## 注册和授权

在隔离 Nacos 3.1.0 就绪后，以默认配置启动，不带模拟 profile。

```powershell
java -jar target/order-mcp-server-1.0.0.jar
```

Nacos 应出现 `mercury-orders::1.0.0` 的临时实例及两个工具。Gateway 在下一轮发现后可查看技术目录，默认无业务授权。用于网关演示时，可在 XINGYUN v2 的 assets 和 grants 中分别追加下面的条目，保留原有资产及规则，递增 version 后原子替换。ADMIN 使用相同结构保存草稿并发布。仅在独立演示环境使用该规则，M3LiveChecks 要求保持原始默认策略。

```yaml
assets:
  - asset: {environment: local, namespace: public, serverId: mercury-orders, originalToolName: describeStatus}
    published: true
    exposure: true
grants:
  - asset: {environment: local, namespace: public, serverId: mercury-orders, originalToolName: describeStatus}
    application: mercury-demo
    subjectType: ROLE
    subjectId: mcp-admin
    enabled: true
```

使用 Demo 管理员通过入口 `http://127.0.0.1:8080/mcp` 调用 `mercury-orders_tools_describeStatus`，参数同上。默认部署的 queryOrder 即便在网关获得授权也会因缺少可信下游身份而拒绝。正式接入须实现 TrustedCallerVerifier 并按业务改写 DataAccessPolicy。禁止把模拟器带入真实环境。配置与错误排查参见 [Starter 说明](../../mercury-mcp-server-spring-boot-starter/README.md)和[公共契约](../../docs/V2.0_SERVER_CONTRACT.md)。

## M5 可信调用

给本进程设置 MERCURY_GATEWAY_PUBLIC_KEY，关闭 local-simulation。私钥只配置到 Gateway。按[身份契约](../../docs/V2.0_IDENTITY_CONTEXT.md)隔离部署，受保护工具缺失验证默认拒绝。订单专项使用 order-user-token 或 order-app-token，校验 DEMO-1 的 source、traceId、parentRequestId 和 DEMO-2 的 ACCESS_DENIED。功能 NOT_RUN。
