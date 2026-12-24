package demo.mercury.gateway;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Objects;

import com.alibaba.cloud.ai.mcp.nacos.service.NacosMcpOperationService;
import com.alibaba.nacos.api.exception.NacosException;
import io.modelcontextprotocol.server.McpSyncServer;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.SpringApplication;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Primary;

/** 手工端到端验收使用的故障入口，生产 JAR 不包含此类。 */
public final class FaultInjectionGateway {
    public static void main(String[] args) {
        SpringApplication.run(new Class<?>[]{McpGatewayApplication.class, Faults.class}, args);
    }

    @Configuration(proxyBeanMethods = false)
    static class Faults {
        @Bean
        @Primary
        ToolCatalog faultCatalog(NacosMcpOperationService nacos, com.alibaba.cloud.ai.mcp.nacos.NacosMcpProperties properties,
                @Value("${mercury.test-fault-dir}") Path flags) throws NacosException {
            Objects.requireNonNull(flags, "mercury.test-fault-dir");
            if (!Files.isDirectory(flags)) {
                throw new IllegalStateException("mercury.test-fault-dir is not a directory: " + flags);
            }
            return new ToolCatalog(nacos, properties, "local") {
                @Override
                void write(ToolRef tool, Snapshot snapshot, boolean enabled) throws NacosException {
                    if (DemoTools.RESEARCH.equals(tool) && Files.exists(flags.resolve("nacos-write"))) {
                        throw new NacosException(500, "Simulated Nacos write failure");
                    }
                    super.write(tool, snapshot, enabled);
                }
            };
        }

        @Bean
        @Primary
        GatewayToolRegistry faultRegistry(McpSyncServer server, ToolCatalog catalog,
                @Value("${mercury.test-fault-dir}") Path flags) {
            return new GatewayToolRegistry(server, catalog) {
                @Override
                synchronized void apply(ToolCatalog.ToolRef tool, ToolCatalog.Snapshot state) {
                    if (DemoTools.RESEARCH.equals(tool) && Files.exists(flags.resolve("registry-write"))) {
                        throw new IllegalStateException("Simulated Gateway registry failure");
                    }
                    super.apply(tool, state);
                }
            };
        }
    }


}
