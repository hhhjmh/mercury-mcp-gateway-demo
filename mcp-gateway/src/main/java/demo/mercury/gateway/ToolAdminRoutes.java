package demo.mercury.gateway;

import java.util.Map;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.servlet.function.RouterFunction;
import org.springframework.web.servlet.function.RouterFunctions;
import org.springframework.web.servlet.function.ServerResponse;

@Configuration(proxyBeanMethods = false)
class ToolAdminRoutes {
    private static final Logger log = LoggerFactory.getLogger(ToolAdminRoutes.class);
    private static final String ROOT = "/admin/mcp/tools";

    @Bean
    RouterFunction<ServerResponse> toolManagement(ToolAdministration admin, PermissionPolicy policy, AuditJournal journal,
            @org.springframework.beans.factory.annotation.Value("${MERCURY_CATALOG_KEY:}") String key,
            @org.springframework.beans.factory.annotation.Value("${mercury.internal-key}") String internal,
            @org.springframework.beans.factory.annotation.Value("${MERCURY_ADMIN_PULL_KEY:}") String pull) {
        if (!pull.isBlank() && pull.equals(internal)) throw new IllegalArgumentException("Independent pull credential required");
        if (!key.isBlank() && (key.equals(internal) || key.equals(pull)
                || key.matches("(research|customer|admin|application|order-[a-z]+)-token"))) {
            throw new IllegalArgumentException("Independent catalog credential required");
        }
        return RouterFunctions.route()
                .GET("/admin/mcp/permission-status", request -> ServerResponse.ok().body(policy.status()))
                .GET("/admin/mcp/audits/status", request -> ServerResponse.ok().body(journal.status()))
                .POST("/admin/mcp/audits/query", request -> {
                    try {
                        return ServerResponse.ok().body(journal.query(request.body(demo.mercury.permission.AuditQuery.Calls.class)));
                    } catch (Exception unavailable) {
                        return ServerResponse.status(HttpStatus.SERVICE_UNAVAILABLE).build();
                    }
                })
                .GET(ROOT, request -> ServerResponse.ok().body(admin.list()))
                .GET(ROOT + "/{toolName}/status",
                        request -> ServerResponse.ok().body(admin.status(request.pathVariable("toolName"))))
                .POST(ROOT + "/{toolName}/disable", request -> readOnly())
                .POST(ROOT + "/{toolName}/enable", request -> readOnly())
                .build()
                .filter((request, next) -> {
                    var keys = request.headers().header("X-Mercury-Catalog-Key");
                    if (key.isBlank() || keys.size() != 1 || !java.security.MessageDigest.isEqual(
                            key.getBytes(java.nio.charset.StandardCharsets.UTF_8),
                            keys.get(0).getBytes(java.nio.charset.StandardCharsets.UTF_8))) {
                        log.info("mcp admin method={} outcome=denied", request.method());
                        return ServerResponse.status(HttpStatus.UNAUTHORIZED).build();
                    }
                    try {
                        return next.handle(request);
                    } catch (ResponseStatusException exception) {
                        return ServerResponse.status(exception.getStatusCode()).body(Map.of("error", exception.getReason()));
                    }
                });
    }

    private ServerResponse readOnly() {
        return ServerResponse.status(HttpStatus.METHOD_NOT_ALLOWED)
                .body(Map.of("error", "USE_ADMIN_OR_LOCAL_POLICY"));
    }
}
