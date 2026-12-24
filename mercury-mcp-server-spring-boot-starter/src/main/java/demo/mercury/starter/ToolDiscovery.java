package demo.mercury.starter;

import java.lang.reflect.Method;
import java.lang.reflect.Modifier;
import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import demo.mercury.permission.ToolAsset;
import io.modelcontextprotocol.server.McpServerFeatures.SyncToolSpecification;
import io.modelcontextprotocol.spec.McpSchema;
import org.springframework.ai.mcp.McpToolUtils;
import org.springframework.ai.tool.annotation.Tool;
import org.springframework.ai.tool.metadata.ToolMetadata;
import org.springframework.ai.tool.method.MethodToolCallback;
import org.springframework.ai.tool.support.ToolDefinitions;
import org.springframework.ai.tool.support.ToolUtils;
import org.springframework.ai.util.json.schema.JsonSchemaGenerator;
import org.springframework.beans.factory.config.ConfigurableListableBeanFactory;
import org.springframework.core.MethodIntrospector;
import org.springframework.util.Assert;
import org.springframework.util.ReflectionUtils;

final class ToolDiscovery {
    private static final ObjectMapper JSON = new ObjectMapper();

    static List<SyncToolSpecification> discover(ConfigurableListableBeanFactory beans, String environment,
            String namespace, String server, ToolInvocation invocation) {
        var tools = new TreeMap<String, SyncToolSpecification>();
        for (String beanName : beans.getBeanDefinitionNames()) {
            Class<?> type = beans.getType(beanName, false);
            if (type == null || type.getName().startsWith("org.springframework.") || type.getName().startsWith("java.")) {
                continue;
            }
            var methods = MethodIntrospector.selectMethods(type,
                    (ReflectionUtils.MethodFilter) method -> method.isAnnotationPresent(Tool.class));
            for (Method method : methods) {
                Assert.isTrue(Modifier.isPublic(method.getModifiers()) && !Modifier.isStatic(method.getModifiers()),
                        () -> "@Tool requires a public instance method: " + method);
                Assert.isTrue(Arrays.stream(method.getParameters()).allMatch(p -> p.isNamePresent()),
                        () -> "Compile @Tool with -parameters: " + method);
                String explicitName = method.getAnnotation(Tool.class).name();
                Assert.isTrue(explicitName.isEmpty() || !explicitName.isBlank(), "INVALID_NAME");
                String name = ToolUtils.getToolName(method);
                new ToolAsset(environment, namespace, server, name);
                Assert.isTrue(!tools.containsKey(name), () -> "Duplicate @Tool name: " + name);
                tools.put(name, specification(beans.getBean(beanName), method, invocation));
            }
        }
        Assert.notEmpty(tools, "No @Tool methods found on Spring beans");
        return List.copyOf(tools.values());
    }

    private static SyncToolSpecification specification(Object bean, Method method, ToolInvocation invocation) {
        Assert.isInstanceOf(method.getDeclaringClass(), bean, "Use a class-based proxy for @Tool");
        var definition = ToolDefinitions.from(method);
        var converter = ToolUtils.getToolCallResultConverter(method);
        var callback = MethodToolCallback.builder().toolDefinition(definition).toolMetadata(ToolMetadata.from(method))
                .toolObject(bean).toolMethod(method).toolCallResultConverter((result, type) -> {
                    try {
                        return converter.convert(result, type);
                    } catch (RuntimeException error) {
                        throw new ToolInvocation.OutputFailure();
                    }
                })
                .build();
        var input = schema(definition.inputSchema());
        var base = McpToolUtils.toSyncToolSpecification(callback).tool();
        var tool = McpSchema.Tool.builder().name(base.name()).description(base.description()).inputSchema(base.inputSchema());
        // 兼容原 String 工具的文本内容。结构化响应只用于对象类型。
        var output = schema(JsonSchemaGenerator.generateForType(method.getGenericReturnType()));
        boolean structured = "object".equals(output.get("type"));
        if (structured) tool.outputSchema(output);
        var binding = new ToolInvocation.Binding(callback, method.isAnnotationPresent(PublicTool.class),
                input, structured ? output : null);
        return SyncToolSpecification.builder().tool(tool.build())
                .callHandler((exchange, request) -> invocation.call(binding, exchange, request)).build();
    }

    private static Map<String, Object> schema(String json) {
        try {
            return JSON.readValue(json, new TypeReference<>() {});
        } catch (JsonProcessingException e) {
            throw new IllegalArgumentException("Invalid generated schema", e);
        }
    }

    private ToolDiscovery() {}
}
