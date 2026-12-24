# Mercury Java MCP Server Starter

适用于 JDK 17、Spring Boot 3.5.10、Spring AI 1.1.2、Alibaba Registry 1.1.2.3 和 MCP Java SDK 0.17.0。可直接复制[独立订单示例](../examples/order-mcp-server/README.md)，不要求使用 Mercury 父工程或固定包名。M3 开发完成待评审，以下运行验证均为 NOT_RUN。

## 接入

1. 在制品尚未发布时，先在仓库根目录安装本地 Maven 制品。

```powershell
mvn -pl mercury-mcp-server-spring-boot-starter -am -DskipTests install
```

2. 业务工程使用 Spring Boot Maven 父 POM，Java 17，保留 `-parameters`。依赖只需下列一项。可执行 JAR 按普通 Boot 项目加入 spring-boot-maven-plugin。

```xml
<dependency>
  <groupId>demo.mercury</groupId>
  <artifactId>mercury-mcp-server-spring-boot-starter</artifactId>
  <version>0.1.0-SNAPSHOT</version>
</dependency>
```

3. 在应用扫描范围内编写业务 Bean。以下是无需身份的合成示例。省略 `@PublicTool` 时自动进入受保护路径。

```java
import demo.mercury.starter.PublicTool;
import org.springframework.ai.tool.annotation.Tool;
import org.springframework.stereotype.Service;

@Service
public class StatusTools {
    public record Status(String id, String state) {}

    @PublicTool
    @Tool(description = "查询合成任务状态")
    public Status queryStatus(String id) {
        return new Status(id, "READY");
    }
}
```

4. 为每个服务设置唯一名称。以下配置用于本地。启动类按普通 `@SpringBootApplication` 编写。

```yaml
server:
  address: 127.0.0.1
  port: 18088
spring:
  ai:
    mcp.server.name: team-status
    alibaba.mcp.nacos:
      server-addr: 127.0.0.1:8848
      register.host: 127.0.0.1
```

5. 在独立环境构建启动，回读 Nacos 的 `team-status::1.0.0` 实例、工具和 Schema。使用入口管理员凭据查询 `GET /admin/mcp/tools`，确认 `team-status_tools_queryStatus` 已发现。此时业务默认关闭。按[策略说明](../README.md#v2-策略契约)通过 Admin 发布或原子替换本地配置，设置发布和曝光，并添加对应应用和主体授权。用 SDK 列表及调用验证。不要在 Nacos 修改业务状态。

## 配置与扩展

| 配置键 | 默认值及约束 |
|---|---|
| spring.ai.mcp.server.enabled | true，false 关闭 Server 与 Mercury 自动配置。停用时一并移除显式注册开关 |
| spring.ai.mcp.server.name | 必填。服务与工具名规则见[公共契约](../docs/V2.0_SERVER_CONTRACT.md) |
| spring.ai.mcp.server.version | 1.0.0，使用字母、数字、点、下划线、连字符 |
| spring.ai.mcp.server.protocol、type | STREAMABLE、SYNC，M3 仅支持 WebMVC 同步方法 |
| spring.ai.mcp.server.streamable-http.mcp-endpoint | /mcp，调整时同步核对 Nacos exportPath |
| server.port | Boot 默认 8080，本地入口已占用，业务项目应另选端口 |
| spring.ai.alibaba.mcp.nacos.register.enabled | true，false 仅提供本地 MCP Server，不连接 Nacos |
| spring.ai.alibaba.mcp.nacos.server-addr、namespace | 注册开启时地址必填，默认命名空间 public |
| spring.ai.alibaba.mcp.nacos.register.host、port | 官方默认自动选 IP 和监听端口。多网卡指定 Gateway 可达 IP，显式端口 1–65535。官方环境变量 NACOS_MCP_SERVER_HOST、NACOS_MCP_SERVER_PORT 可覆盖 |
| mercury.mcp.environment | local，须与 Gateway 资产作用域对齐。通过独立命名空间或注册中心隔离环境 |
| mercury.mcp.gateway-service-id | mercury-gateway，只有校验器验证过的服务标识可参与匹配 |

`ServerDefaults` 在官方装配前加入低优先级配置。`MercuryServerAutoConfiguration` 提供一组 SDK SyncToolSpecification，官方组件创建唯一 MCP Server、传输层和 Registry。`ToolDiscovery` 处理公开实例方法、多工具、同名及分隔符冲突，使用 Spring AI 方法定义、回调和 Schema。输入 DTO 建议用 record，明确可选参数用 `@ToolParam(required=false)`。对象返回值自动声明输出，旧 String 工具保留文本。不要同时提供手写工具清单、ToolCallbackProvider、额外 MCP Server 或打开其他工具扫描和转换器。代理需能调用目标类的公开方法。

受保护工具需在业务工程实现两个 Spring Bean，任一缺失均拒绝。通过 `@Bean` 或 `@Component` 提供时自动替代默认实现。

- `TrustedCallerVerifier.verify(exchange, request)` 由部署方核验真实服务凭据和上下文，再返回 `Caller(serviceId, McpIdentity, traceId)`。校验失败返回 null。不要把客户端头、_meta 或业务参数当作证明。复用 `McpIdentity.applicationOnly(app)` 或已验证的用户、部门、角色及应用。完整跨服务凭据方案在 M5 评审。
- `DataAccessPolicy.allows(context, arguments)` 在参数通过 Schema 后按原工具名、可信主体和业务对象校验数据范围，只返回明确允许的组合。未匹配的分支返回 false。多工具应逐个限定。Gateway 管理的工具授权不能替代数据检查。
- 业务方法需要身份时声明 Spring AI `ToolContext` 参数，通过 `InvocationContext.from(context)` 读取。框架不将其列入输入 Schema。每次调用创建独立对象，无 ThreadLocal 或跨会话缓存。公开工具跳过两个校验，身份为空。业务层不可保存上下文供后续请求复用。
- 业务失败可抛 `new ToolFailure(ToolFailure.Code.BUSINESS_ERROR)`，下游错误用 `DOWNSTREAM_ERROR`。按[错误契约](../docs/V2.0_SERVER_CONTRACT.md)返回安全类别。已知超时单独归类，未知异常统一 INTERNAL_ERROR，Starter 不重放调用。日志只记录请求标识、服务、工具、必要主体、结果和微秒耗时。默认抑制 Spring AI 方法参数转换的原始 WARN。启用第三方调试日志前检查脱敏。

## 注册边界和排障

`MercuryRegistryOperations` 通过官方缺省 Bean 扩展点复用注册客户端。新服务按 M1 约定附加 `mercury.outputSchema`，同版本先核对输出。官方 Registry 仍负责工具定义与兼容检查、订阅、端口选择、注册。Nacos SDK 管理临时实例健康及运行中重连。正常关闭按实际 service、group 和 instance 注销，保留定义。同版本结构冲突须换版本。未注册成功时阻止启动就绪，排除冷启动故障后重新启动。自定义 NacosMcpOperationService 会替换此扩展，需自行保证注销和元数据契约。

| 现象 | 检查 |
|---|---|
| 没找到工具、工具重名 | 检查 Spring Bean、公开方法、编译参数名、官方 @Tool、保留分隔符与重复回调 |
| 注册失败或无实例 | 核对地址、命名空间、版本、绑定地址、同版本 Schema、临时实例设置、服务端及 gRPC 可达性 |
| 管理目录有定义，列表没有 | 核对健康、发布、曝光、策略版本、有效期和应用与主体的同条授权 |
| 下游 UNAUTHENTICATED / ACCESS_DENIED | 检查验证器和数据规则。不应为绕过拒绝将真实业务改为公开 |
| 只有文本结果 | String 工具走兼容路径。对象输出请对比直连 SDK 及管理目录，官方 Gateway 不保证透传全部扩展 |

## M7

以下仅供 M7。所有测试状态 **NOT_RUN**。使用 Windows、完整 JDK 17 和 Maven。脚本安装 Starter 到本地仓库，再按独立 POM 打包，使用该包实际依赖运行测试类。

| 层次 | 命令或入口 | 核验内容 |
|---|---|---|
| 组件 | `.\m3-checks.ps1` 中 M3Checks | 装配开关、扩展替换、重复及歧义名称、多工具、输入输出 Schema 和 Nacos 扩展 |
| 模拟 | 同一 M3Checks | 身份缺失、伪造、服务不符、纯应用、数据拒绝、参数错误、业务执行计数、错误映射、不重放、并发和清理、日志与关联标识 |
| 真实 | `.\m3-checks.ps1 -Live` 追加 M3LiveChecks | 启动三个独立 JAR，回读实例、管理目录、授权列表、两条旧路由和新服务直连，核对多实例、停机注销、离线拒绝、重启及唯一性 |

真实层须准备全新隔离 Nacos 3.1.0（127.0.0.1:8848、public）、按[手动启动](../README.md#手动启动顺序)只起 Gateway 和入口，使用随包 XINGYUN v2 策略和相同内部密钥。不要启动业务进程，保持 8081、8082、18086、18087 空闲。不要复用旧数据。脚本只管理自身创建的业务子进程，经 JDK 本地 Attach 和 Spring Boot Admin MBean 请求正常退出，超时或强退判失败。日志在 `.demo-runtime/m3-*.log`。必须核对进程退出码和残留线程。

另在隔离环境验证订单工程本机模拟模式、注册中心短暂离线及恢复、定义冲突和兼容变更。记录重连后实例唯一性、丢失全部健康实例期间的拒绝和恢复耗时。对照公共契约复验 Java/Python 与双模式，记录第三方组件日志。不得仅凭测试进程打印 PASS 判定验收完成。

## M5 可信调用

Java 自动配置从 MERCURY_GATEWAY_PUBLIC_KEY 加载本地公钥。自定义 TrustedCallerVerifier 可替换它。私钥只配置到 Gateway。按[身份契约](../docs/V2.0_IDENTITY_CONTEXT.md)隔离部署，受保护工具缺失验证默认拒绝。订单专项使用 order-user-token 或 order-app-token，校验 DEMO-1 的 source、traceId、parentRequestId 和 DEMO-2 的 ACCESS_DENIED。功能 NOT_RUN。
