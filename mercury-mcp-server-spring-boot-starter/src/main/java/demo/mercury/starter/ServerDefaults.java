package demo.mercury.starter;

import java.util.Map;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.env.EnvironmentPostProcessor;
import org.springframework.core.env.ConfigurableEnvironment;
import org.springframework.core.env.MapPropertySource;

/** 在官方自动配置条件求值前提供低优先级默认值。 */
public final class ServerDefaults implements EnvironmentPostProcessor {
    static final String MCP = "spring.ai.mcp.server.";
    static final String NACOS = "spring.ai.alibaba.mcp.nacos.";

    @Override
    public void postProcessEnvironment(ConfigurableEnvironment env, SpringApplication application) {
        if (!env.getProperty(MCP + "enabled", Boolean.class, true)) return;
        env.getPropertySources().addLast(new MapPropertySource("mercuryServerDefaults", Map.of(
                MCP + "protocol", "STREAMABLE",
                MCP + "annotation-scanner.enabled", false,
                MCP + "tool-callback-converter", false,
                // Spring AI 参数转换失败的 WARN 会包含原始异常及输入值。
                "logging.level.org.springframework.ai.tool.method.MethodToolCallback", "OFF",
                "logging.level.io.modelcontextprotocol", "OFF",
                "logging.level.com.alibaba.cloud.ai.mcp", "OFF",
                "logging.level.com.alibaba.nacos", "OFF",
                "logging.level.org.apache.catalina.core.ContainerBase", "OFF",
                NACOS + "namespace", "public",
                NACOS + "register.enabled", true)));
    }
}
