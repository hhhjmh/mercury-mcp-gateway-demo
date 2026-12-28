# Mercury Java Starter

快速接入见 [独立订单工程](../examples/order-mcp-server/README.md)。在 Spring Boot 3.5.10 和 Java 17 工程中引入以下依赖。

```xml
<dependency>
  <groupId>demo.mercury</groupId>
  <artifactId>mercury-mcp-server-spring-boot-starter</artifactId>
  <version>0.1.0-SNAPSHOT</version>
</dependency>
```

- ServerDefaults 提供 Streamable HTTP 和 Nacos 默认设置，保留同步工具调用。无需额外开启 Spring AI 工具扫描器。
- ToolDiscovery 从 Spring Bean 发现 `@Tool` 并生成 Schema。服务名与工具名不得包含 `_tools_`。
- ToolInvocation 在执行受保护工具前验证身份并调用 DataAccessPolicy。缺少可信身份或数据权限时拒绝。`@PublicTool` 限于不依赖身份的公开演示内容。
- MercuryRegistryOperations 处理 Nacos 3.1.0 的返回 Schema 扩展及正常注销。
- 验签使用 `MERCURY_GATEWAY_PUBLIC_KEY`。真实业务可实现 TrustedCallerVerifier。不要将 Gateway 私钥分发给业务服务。

[平台配置与信任边界](../docs/ARCHITECTURE.md)
