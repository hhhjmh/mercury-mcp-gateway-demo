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
import org.springframework.beans.factory.annotation.Value;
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
    PermissionProvider permissionProvider(@Value("${mercury.mcp.permission.mode:LOCAL}") String mode,
            @Value("${mercury.permissions.file:}") String file,
            @Value("${mercury.mcp.permission.admin-url:http://127.0.0.1:19090}") String adminUrl,
            @Value("${mercury.mcp.permission.admin-pull-key:}") String pullKey) {
        return switch (mode) {
            case "LOCAL" -> new LocalPermissionProvider(file);
            case "XINGYUN" -> throw new IllegalArgumentException("XINGYUN (Apollo) provider not configured");
            case "ADMIN" -> new AdminPermissionProvider(adminUrl, pullKey);
            default -> throw new IllegalArgumentException("Unsupported permission mode");
        };
    }

    @Bean
    PermissionTransport permissionTransport(@Qualifier("mcpServerObjectMapper") ObjectMapper mapper,
            ToolCatalog catalog, PermissionPolicy policy) {
        var transport = WebMvcStreamableServerTransportProvider.builder()
                .jsonMapper(new JacksonMcpJsonMapper(mapper))
                .mcpEndpoint("/mcp")
                .contextExtractor(request -> McpTransportContext.create(Map.of(
                        PermissionTransport.IDENTITY, request.attribute(PermissionTransport.IDENTITY).orElseThrow(),
                        Admission.KEY, request.attribute(Admission.KEY).orElseThrow())))
                .build();
        return new PermissionTransport(transport, catalog, policy);
    }

    /** 所有 HTTP 方法在进入 SDK 前校验 Bearer 令牌，身份写入每个请求的上下文。 */
    @Bean
    RouterFunction<ServerResponse> webMvcStreamableServerRouterFunction(PermissionTransport transport,
            IdentitySource identities) {
        Map<String, SessionOwner> sessionOwners = new ConcurrentHashMap<>();
        transport.onSessionClosed(sessionOwners::remove);
        return transport.router().filter((request, next) -> {
            var headers = request.headers().header("Authorization");
            var identity = headers.size() == 1 && headers.get(0).startsWith("Bearer ")
                    ? identities.authenticate(headers.get(0).substring(7)) : null;
            if (identity == null) {
                log.info("mcp auth traceId={} outcome=denied", java.util.UUID.randomUUID());
                return ServerResponse.status(HttpStatus.UNAUTHORIZED).build();
            }
            if (transport.stopping() && !HttpMethod.DELETE.equals(request.method())) {
                return ServerResponse.status(HttpStatus.SERVICE_UNAVAILABLE).build();
            }
            var hop = Admission.Hop.create();
            log.info("mcp ingress traceId={} requestId={} parentRequestId={} stage=AUTHENTICATED",
                    hop.traceId(), hop.requestId(), hop.parentRequestId());
            var owner = new SessionOwner(identity.userId(), identity.application());
            List<String> sessionIds = request.headers().header(SESSION_HEADER);
            String sessionId = request.headers().firstHeader(SESSION_HEADER);
            if (sessionIds.size() > 1 || (sessionId != null && !owner.equals(sessionOwners.get(sessionId)))) {
                log.info("mcp session-auth traceId={} requestId={} outcome=denied", hop.traceId(), hop.requestId());
                return ServerResponse.notFound().build();
            }
            request.attributes().put(PermissionTransport.IDENTITY, identity);
            request.attributes().put(Admission.KEY, hop);
            ServerResponse response = next.handle(request);
            String newSession = response.headers().getFirst(SESSION_HEADER);
            if (response.statusCode().is2xxSuccessful() && newSession != null && sessionId == null) {
                sessionOwners.put(newSession, owner);
            }
            if (sessionId != null && (response.statusCode().value() == 404
                    || HttpMethod.DELETE.equals(request.method()) && response.statusCode().is2xxSuccessful())) {
                sessionOwners.remove(sessionId, owner);
            }
            return response;
        });
    }

    private record SessionOwner(String userId, String application) {}
}
