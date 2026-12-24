package demo.mercury.gateway;

import java.nio.file.Files;
import java.nio.file.Path;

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
        GatewayToolRegistry faultRegistry(McpSyncServer server, ToolCatalog catalog, DownstreamCalls calls,
                @Value("${mercury.test-fault-dir}") Path flags) {
            return new GatewayToolRegistry(server, catalog, calls) {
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
