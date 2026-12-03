package demo.mercury.gateway;

import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.modelcontextprotocol.common.McpTransportContext;
import io.modelcontextprotocol.json.jackson.JacksonMcpJsonMapper;
import io.modelcontextprotocol.server.transport.WebMvcStreamableServerTransportProvider;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.ai.mcp.server.autoconfigure.McpServerStreamableHttpWebMvcAutoConfiguration;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.annotation.Bean;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.web.servlet.function.RouterFunction;
import org.springframework.web.servlet.function.ServerResponse;

@EnableScheduling
@SpringBootApplication(exclude = McpServerStreamableHttpWebMvcAutoConfiguration.class)
public class McpGatewayApplication {
    private static final String SESSION_HEADER = "Mcp-Session-Id";
    private static final Logger log = LoggerFactory.getLogger(McpGatewayApplication.class);

    public static void main(String[] args) {
        SpringApplication.run(McpGatewayApplication.class, args);
    }

    @Bean
    PermissionTransport permissionTransport(@Qualifier("mcpServerObjectMapper") ObjectMapper mapper,
            ToolCatalog catalog, PermissionPolicy policy) {
        var transport = WebMvcStreamableServerTransportProvider.builder()
                .jsonMapper(new JacksonMcpJsonMapper(mapper))
                .mcpEndpoint("/mcp")
                .contextExtractor(request -> McpTransportContext.create(Map.of(
                        PermissionTransport.IDENTITY, request.attribute(PermissionTransport.IDENTITY).orElseThrow())))
                .build();
        return new PermissionTransport(transport, catalog, policy);
    }

    /** 所有 HTTP 方法在进入 SDK 前校验内部凭据，身份写入每个请求的上下文。 */
    @Bean
    RouterFunction<ServerResponse> webMvcStreamableServerRouterFunction(PermissionTransport transport,
            InternalIdentity identities) {
        Map<String, String> sessionOwners = new ConcurrentHashMap<>();
        return transport.router().filter((request, next) -> {
            String identity = identities.verified(request);
            if (identity == null) {
                log.info("mcp internal-auth method={} outcome=denied", request.method());
                return ServerResponse.status(HttpStatus.UNAUTHORIZED).build();
            }
            List<String> sessionIds = request.headers().header(SESSION_HEADER);
            String sessionId = request.headers().firstHeader(SESSION_HEADER);
            if (sessionIds.size() > 1 || (sessionId != null && !identity.equals(sessionOwners.get(sessionId)))) {
                log.info("mcp session-auth identity={} method={} outcome=denied", identity, request.method());
                return ServerResponse.notFound().build();
            }
            request.attributes().put(PermissionTransport.IDENTITY, identity);
            ServerResponse response = next.handle(request);
            String newSession = response.headers().getFirst(SESSION_HEADER);
            if (response.statusCode().is2xxSuccessful() && newSession != null) {
                sessionOwners.put(newSession, identity);
            }
            if (HttpMethod.DELETE.equals(request.method()) && response.statusCode().is2xxSuccessful()
                    && sessionId != null) {
                sessionOwners.remove(sessionId, identity);
            }
            return response;
        });
    }
}
