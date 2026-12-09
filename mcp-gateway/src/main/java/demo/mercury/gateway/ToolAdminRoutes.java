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
    RouterFunction<ServerResponse> toolManagement(ToolAdministration admin, InternalIdentity identities, PermissionPolicy policy) {
        return RouterFunctions.route()
                .GET("/admin/mcp/permission-status", request -> ServerResponse.ok().body(policy.status()))
                .GET(ROOT, request -> ServerResponse.ok().body(admin.list()))
                .GET(ROOT + "/{toolName}/status",
                        request -> ServerResponse.ok().body(admin.status(request.pathVariable("toolName"))))
                .POST(ROOT + "/{toolName}/disable",
                        request -> ServerResponse.ok().body(admin.change(request.pathVariable("toolName"), false, "admin")))
                .POST(ROOT + "/{toolName}/enable",
                        request -> ServerResponse.ok().body(admin.change(request.pathVariable("toolName"), true, "admin")))
                .build()
                .filter((request, next) -> {
                    String actor = identities.verified(request);
                    if (!"admin".equals(actor)) {
                        log.info("mcp admin actor={} method={} path={} outcome=denied",
                                actor, request.method(), request.path());
                        return ServerResponse.status(actor == null ? HttpStatus.UNAUTHORIZED : HttpStatus.FORBIDDEN)
                                .build();
                    }
                    try {
                        return next.handle(request);
                    } catch (ResponseStatusException exception) {
                        return ServerResponse.status(exception.getStatusCode()).body(Map.of("error", exception.getReason()));
                    }
                });
    }
}
