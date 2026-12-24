package demo.mercury.starter;

import java.util.List;
import demo.mercury.permission.GatewayToken;
import demo.mercury.permission.ToolAsset;

import com.alibaba.cloud.ai.autoconfigure.mcp.register.NacosMcpRegisterAutoConfiguration;
import com.alibaba.cloud.ai.mcp.nacos.NacosMcpProperties;
import com.alibaba.cloud.ai.mcp.nacos.service.NacosMcpOperationService;
import com.alibaba.cloud.ai.mcp.register.NacosMcpRegisterProperties;
import com.alibaba.nacos.api.exception.NacosException;
import io.modelcontextprotocol.server.McpServerFeatures.SyncToolSpecification;
import org.springframework.ai.mcp.server.common.autoconfigure.properties.McpServerProperties;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.config.ConfigurableListableBeanFactory;
import org.springframework.boot.autoconfigure.AutoConfiguration;
import org.springframework.boot.autoconfigure.condition.ConditionalOnMissingBean;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.core.env.Environment;
import org.springframework.util.Assert;

import static demo.mercury.starter.ServerDefaults.MCP;
import static demo.mercury.starter.ServerDefaults.NACOS;

@AutoConfiguration(before = NacosMcpRegisterAutoConfiguration.class)
@ConditionalOnProperty(name = MCP + "enabled", havingValue = "true", matchIfMissing = true)
public class MercuryServerAutoConfiguration {
    @Bean
    @ConditionalOnMissingBean
    TrustedCallerVerifier trustedCallerVerifier(Environment env, McpServerProperties properties) throws Exception {
        String file = env.getProperty("MERCURY_GATEWAY_PUBLIC_KEY", "");
        if (file.isBlank()) return (exchange, request) -> null;
        var key = GatewayToken.publicKey(java.nio.file.Path.of(file));
        String gateway = env.getProperty("mercury.mcp.gateway-service-id", "mercury-gateway");
        String environment = env.getProperty("mercury.mcp.environment", "local");
        String namespace = env.getProperty(NACOS + "namespace", "public");
        return (exchange, request) -> {
            try {
                var target = new ToolAsset(environment, namespace, properties.getName(), request.name());
                var verified = GatewayToken.verify(key, gateway, target, request.meta(), java.time.Instant.now());
                return verified == null ? null : new TrustedCallerVerifier.Caller(verified.serviceId(),
                        verified.identity(), verified.traceId(), verified.requestId(), verified.policyVersion());
            } catch (Exception invalid) {
                return null;
            }
        };
    }

    @Bean
    @ConditionalOnMissingBean
    DataAccessPolicy dataAccessPolicy() {
        return (context, arguments) -> false;
    }

    @Bean
    List<SyncToolSpecification> mercuryTools(ConfigurableListableBeanFactory beans, Environment env,
            McpServerProperties properties, TrustedCallerVerifier verifier, DataAccessPolicy policy) {
        Assert.hasText(env.getProperty(MCP + "name"), "Missing " + MCP + "name");
        Assert.isTrue(properties.getType() == McpServerProperties.ApiType.SYNC && !properties.isStdio()
                && properties.getProtocol() == McpServerProperties.ServerProtocol.STREAMABLE,
                "Mercury requires SYNC + STREAMABLE HTTP");
        Assert.isTrue(properties.getCapabilities().isTool(), "Mercury requires MCP tool capability");
        Assert.isTrue(!env.getProperty(MCP + "annotation-scanner.enabled", Boolean.class, false)
                && !env.getProperty(MCP + "tool-callback-converter", Boolean.class, false),
                "Do not mix Mercury @Tool discovery with other MCP tool converters");
        Assert.isTrue(properties.getVersion().matches("[A-Za-z0-9_.-]+"), "Invalid " + MCP + "version");
        String gateway = env.getProperty("mercury.mcp.gateway-service-id", "mercury-gateway");
        Assert.isTrue(gateway.matches("[A-Za-z0-9_.-]+"), "Invalid mercury.mcp.gateway-service-id");
        return ToolDiscovery.discover(beans, env.getProperty("mercury.mcp.environment", "local"),
                env.getProperty(NACOS + "namespace", "public"), properties.getName(),
                new ToolInvocation(properties.getName(), gateway, verifier, policy));
    }

    @Bean
    @ConditionalOnMissingBean(NacosMcpOperationService.class)
    @ConditionalOnProperty(name = NACOS + "register.enabled", havingValue = "true")
    MercuryRegistryOperations mercuryRegistryOperations(NacosMcpProperties nacos, NacosMcpRegisterProperties register,
            McpServerProperties properties, @Qualifier("mercuryTools") List<SyncToolSpecification> tools)
            throws NacosException {
        Assert.hasText(nacos.getServerAddr(), "Missing " + NACOS + "server-addr");
        Assert.isTrue(register.isServiceEphemeral() && register.isServiceRegister(),
                "Mercury requires ephemeral instance registration. To disable Nacos use register.enabled=false");
        Assert.isTrue(register.getPort() == -1 || register.getPort() > 0 && register.getPort() <= 65535,
                "Invalid " + NACOS + "register.port");
        return new MercuryRegistryOperations(nacos.getNacosProperties(), properties, tools);
    }
}
