package demo.mercury.starter;

import java.net.SocketTimeoutException;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;
import com.alibaba.nacos.api.ai.model.mcp.McpToolMeta;
import com.alibaba.nacos.api.ai.model.mcp.McpToolSpecification;
import com.fasterxml.jackson.databind.ObjectMapper;
import demo.mercury.permission.McpIdentity;
import demo.mercury.starter.ToolFailure.Code;
import demo.mercury.starter.TrustedCallerVerifier.Caller;
import io.modelcontextprotocol.server.McpServerFeatures.SyncToolSpecification;
import io.modelcontextprotocol.spec.McpSchema.CallToolRequest;
import io.modelcontextprotocol.spec.McpSchema.CallToolResult;
import io.modelcontextprotocol.spec.McpSchema.TextContent;
import org.slf4j.LoggerFactory;
import org.springframework.ai.chat.model.ToolContext;
import org.springframework.ai.tool.annotation.Tool;
import org.springframework.beans.factory.config.ConfigurableListableBeanFactory;
import org.springframework.beans.factory.support.DefaultListableBeanFactory;
import org.springframework.beans.factory.support.RootBeanDefinition;
import org.springframework.ai.mcp.server.common.autoconfigure.properties.McpServerProperties;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.core.env.MapPropertySource;

/** M3-01 组件与 M3-02 模拟。NOT_RUN，留到 M7，无网络。 */
public final class M3Checks {
    private static final String SECRET = "sensitive-test-token";
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final AtomicInteger executions = new AtomicInteger();

    public record Query(String id) {}
    public record Response(String owner, String id) {}

    public static class Fixture {
        @Tool(description = "Read one object")
        public Response read(Query query, ToolContext context) throws SocketTimeoutException {
            executions.incrementAndGet();
            var current = InvocationContext.from(context);
            return switch (query.id()) {
                case "business" -> throw new ToolFailure(Code.BUSINESS_ERROR);
                case "downstream" -> throw new ToolFailure(Code.DOWNSTREAM_ERROR);
                case "timeout" -> throw new SocketTimeoutException(SECRET);
                case "internal" -> throw new IllegalStateException(SECRET);
                default -> new Response(current.identity().application(), query.id());
            };
        }

        @PublicTool
        @Tool(description = "Public health text")
        public String echo(String value, ToolContext context) {
            check(InvocationContext.from(context).identity() == null, "public leaked identity");
            return value;
        }
    }

    public static class FailingConverter implements org.springframework.ai.tool.execution.ToolCallResultConverter {
        @Override
        public String convert(Object result, java.lang.reflect.Type type) {
            throw new IllegalArgumentException(SECRET);
        }
    }

    public static class OutputFixture {
        int count;

        @PublicTool
        @Tool(description = "Fail post execution", resultConverter = FailingConverter.class)
        public String failOutput(String value) {
            count++;
            return value;
        }
    }

    public static class Duplicate {
        @Tool(name = "read") public String other() { return "duplicate"; }
    }

    public static class Ambiguous {
        @Tool(name = "tools_read") public String other() { return "ambiguous"; }
    }

    public static class Invalid {
        @Tool(name = "bad/name") public String other() { return "invalid"; }
    }

    public static void main(String[] args) throws Exception {
        autoConfiguration();
        var caller = new AtomicReference<Caller>();
        var invocation = new ToolInvocation("test", "gateway", (exchange, request) -> caller.get(),
                (ctx, data) -> !"forbidden".equals(data.at("/query/id").asText()));
        var beans = new DefaultListableBeanFactory();
        beans.registerBeanDefinition("fixture", new RootBeanDefinition(Fixture.class));
        var tools = discover(beans, invocation);
        check(tools.size() == 2, "multi-tool");
        var read = tools.get(1);
        check("read".equals(read.tool().name()) && "Read one object".equals(read.tool().description()), "name");
        check(read.tool().inputSchema().required().contains("query")
                && !read.tool().inputSchema().properties().containsKey("context"), "input schema");
        check(JSON.valueToTree(read.tool().outputSchema()).at("/properties/owner/type").asText().equals("string"),
                "output schema");
        var spec = new McpToolSpecification();
        var meta = new McpToolMeta();
        meta.setEnabled(false);
        meta.setInvokeContext(Map.of("retained", "yes"));
        spec.getToolsMeta().put("read", meta);
        MercuryRegistryOperations.appendSchemas(spec, tools);
        MercuryRegistryOperations.appendSchemas(spec, tools);
        check(!meta.isEnabled() && "yes".equals(meta.getInvokeContext().get("retained"))
                && JSON.readTree(meta.getInvokeContext().get("mercury.outputSchema"))
                .equals(JSON.valueToTree(read.tool().outputSchema())), "registration metadata");
        for (var type : List.of(Duplicate.class, Ambiguous.class, Invalid.class)) {
            beans.registerBeanDefinition("other", new RootBeanDefinition(type));
            try {
                discover(beans, invocation);
                throw new AssertionError("accepted " + type);
            } catch (IllegalArgumentException expected) {
                check(expected.getMessage().matches("Duplicate @Tool.*|AMBIGUOUS_GATEWAY_NAME|INVALID_NAME"),
                        "unexpected validation");
            } finally {
                beans.removeBeanDefinition("other");
            }
        }

        var logger = (Logger) LoggerFactory.getLogger(ToolInvocation.class);
        var captured = new ListAppender<ILoggingEvent>();
        captured.start();
        logger.addAppender(captured);
        try {
            var valid = query(SECRET);
            error(call(read, valid), Code.UNAUTHENTICATED);
            var identity = new McpIdentity("employee", "sales", Set.of("reader"), "orders");
            caller.set(new Caller("other", identity, null));
            error(call(read, valid), Code.UNAUTHENTICATED);
            caller.set(new Caller("gateway", null, null));
            error(call(read, valid), Code.UNAUTHENTICATED);
            caller.set(new Caller("gateway", identity, "trace-1"));
            error(call(read, Map.of()), Code.INVALID_ARGUMENT);
            error(call(read, Map.of("query", "wrong")), Code.INVALID_ARGUMENT);
            error(call(read, Map.of("query", Map.of("id", 42))), Code.INVALID_ARGUMENT);
            error(call(read, Map.of("query", Map.of())), Code.INVALID_ARGUMENT);
            error(call(read, Map.of("query", Map.of("id", "ok"), "role", "admin")), Code.INVALID_ARGUMENT);
            error(call(read, query("forbidden")), Code.ACCESS_DENIED);
            check(executions.get() == 0, "invalid input reached business");
            var ok = call(read, valid);
            check(Boolean.FALSE.equals(ok.isError()) && "trace-1".equals(ok.meta().get("traceId"))
                    && ok.structuredContent() instanceof Map<?, ?> value && "orders".equals(value.get("owner")),
                    "structured response");
            error(call(read, query("business")), Code.BUSINESS_ERROR);
            error(call(read, query("downstream")), Code.DOWNSTREAM_ERROR);
            error(call(read, query("timeout")), Code.TIMEOUT);
            var failed = call(read, query("internal"));
            error(failed, Code.INTERNAL_ERROR);
            check(executions.get() == 5, "unexpected retry");
            caller.set(null);
            error(call(read, valid), Code.UNAUTHENTICATED);
            check(Boolean.FALSE.equals(call(tools.get(0), Map.of("value", SECRET)).isError()), "public");
            var lines = captured.list.stream().map(ILoggingEvent::getFormattedMessage).toList();
            check(lines.stream().noneMatch(line -> line.contains(SECRET)), "sensitive log");
            for (var response : List.of(ok, failed)) {
                check(lines.stream().filter(line -> line.contains("requestId=" + response.meta().get("requestId"))
                        && line.contains("traceId=trace-1")).count() == 1, "correlation");
            }
        } finally {
            logger.detachAppender(captured);
            captured.stop();
        }
        var outputBeans = new org.springframework.beans.factory.support.DefaultListableBeanFactory();
        var output = new OutputFixture();
        outputBeans.registerBeanDefinition("output", org.springframework.beans.factory.support.BeanDefinitionBuilder
                .genericBeanDefinition(OutputFixture.class, () -> output).getBeanDefinition());
        var outputSpec = ToolDiscovery.discover(outputBeans, "local", "public", "test", invocation).get(0);
        error(outputSpec.callHandler().apply(null, new CallToolRequest("failOutput", Map.of("value", "x"))), Code.INTERNAL_ERROR);
        check(output.count == 1, "post-execution serialization failure replayed");
        concurrent(beans);
        System.out.println("M3_COMPONENT_AND_SIMULATION PASS");
    }

    @EnableConfigurationProperties(McpServerProperties.class)
    static class PropertiesConfiguration {}

    private static void autoConfiguration() {
        for (boolean enabled : List.of(true, false)) {
            try (var context = new AnnotationConfigApplicationContext()) {
                var environment = context.getEnvironment();
                environment.getPropertySources().addFirst(new MapPropertySource("fixture", Map.of(
                        ServerDefaults.MCP + "enabled", enabled, ServerDefaults.MCP + "name", "fixture",
                        ServerDefaults.NACOS + "register.enabled", false)));
                new ServerDefaults().postProcessEnvironment(environment, null);
                context.register(Fixture.class, PropertiesConfiguration.class, MercuryServerAutoConfiguration.class);
                DataAccessPolicy policy = (ctx, data) -> true;
                context.registerBean("customDataPolicy", DataAccessPolicy.class, () -> policy);
                context.refresh();
                check(context.containsBean("mercuryTools") == enabled, "MCP enable switch");
                check(context.getBean(DataAccessPolicy.class) == policy, "custom bean");
                check(context.getBeansOfType(MercuryRegistryOperations.class).isEmpty(), "Nacos switch");
                if (enabled) {
                    check(context.getBean("mercuryTools", List.class).size() == 2, "auto-configured tools");
                    check(context.getBean(TrustedCallerVerifier.class).verify(null, null) == null, "default deny");
                }
            }
        }
    }

    private static void concurrent(DefaultListableBeanFactory beans) throws Exception {
        // 仅这个模拟验证器把测试夹具映射成可信身份。
        var invocation = new ToolInvocation("test", "gateway", (exchange, request) -> {
            var app = request.meta().get("fixture");
            return app == null ? null : new Caller("gateway", McpIdentity.applicationOnly(app.toString()), null);
        }, (ctx, data) -> ctx.identity().userId() == null);
        var read = discover(beans, invocation).get(1);
        var pool = Executors.newFixedThreadPool(2);
        try {
            var tasks = java.util.stream.IntStream.range(0, 24).mapToObj(i -> pool.submit(() -> {
                String app = "app-" + i;
                var result = read.callHandler().apply(null, new CallToolRequest("read", query("ok"), Map.of("fixture", app)));
                check(result.structuredContent() instanceof Map<?, ?> map && app.equals(map.get("owner")), "isolation");
                error(call(read, query("ok")), Code.UNAUTHENTICATED);
                return result.meta().get("requestId");
            })).toList();
            var ids = new java.util.HashSet<>();
            for (var task : tasks) check(ids.add(task.get()), "duplicate request ID");
        } finally {
            pool.shutdownNow();
        }
    }

    private static List<SyncToolSpecification> discover(ConfigurableListableBeanFactory beans, ToolInvocation invocation) {
        return ToolDiscovery.discover(beans, "local", "public", "test", invocation);
    }

    private static Map<String, Object> query(String id) {
        return Map.of("query", Map.of("id", id));
    }

    private static CallToolResult call(SyncToolSpecification spec, Map<String, Object> data) {
        return spec.callHandler().apply(null, new CallToolRequest(spec.tool().name(), data,
                Map.of("userId", "admin", "serviceId", "gateway", "token", SECRET)));
    }

    private static void error(CallToolResult result, Code code) throws Exception {
        var text = ((TextContent) result.content().get(0)).text();
        var body = JSON.readTree(text);
        check(Boolean.TRUE.equals(result.isError()) && code.name().equals(body.path("code").asText())
                && body.path("requestId").asText().equals(result.meta().get("requestId"))
                && !text.contains(SECRET), "expected " + code);
    }

    static void check(boolean valid, String message) {
        if (!valid) throw new AssertionError(message);
    }
}
