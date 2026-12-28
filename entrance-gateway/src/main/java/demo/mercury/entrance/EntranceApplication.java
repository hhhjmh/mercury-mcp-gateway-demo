package demo.mercury.entrance;

import java.util.List;
import java.util.Locale;
import demo.mercury.permission.McpIdentity;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.cloud.gateway.filter.GatewayFilter;
import org.springframework.cloud.gateway.route.RouteLocator;
import org.springframework.cloud.gateway.route.builder.RouteLocatorBuilder;
import org.springframework.context.annotation.Bean;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.util.Assert;

@SpringBootApplication
public class EntranceApplication {
    private static final Logger log = LoggerFactory.getLogger(EntranceApplication.class);

    public static void main(String[] args) {
        SpringApplication.run(EntranceApplication.class, args);
    }

    @Bean
    RouteLocator mcpRoute(RouteLocatorBuilder builder, @Value("${mercury.internal-key}") String internalKey, IdentitySource source) {
        return builder.routes()
                .route("mercury-mcp", route -> route.path("/mcp")
                        .filters(filters -> filters.filter(bearerAuthentication(internalKey, source)))
                        .uri("http://127.0.0.1:19000"))
                .build();
    }

    /** 身份来源独立于治理模式，内部请求头由入口重新写入。 */
    private GatewayFilter bearerAuthentication(String internalKey, IdentitySource source) {
        Assert.hasText(internalKey, "MERCURY_INTERNAL_KEY must be set");
        return (exchange, chain) -> {
            String trace = java.util.UUID.randomUUID().toString();
            String id = java.util.UUID.randomUUID().toString();
            log.info("entrance traceId={} requestId={} stage=RECEIVED", trace, id);
            exchange.getResponse().getHeaders().set(McpIdentity.TRACE_HEADER, trace);
            List<String> authorizations = exchange.getRequest().getHeaders().getOrEmpty(HttpHeaders.AUTHORIZATION);
            String authorization = authorizations.size() == 1 ? authorizations.get(0) : "";
            McpIdentity identity = authorization.regionMatches(true, 0, "Bearer ", 0, 7)
                    ? source.authenticate(authorization.substring(7)) : null;
            if (identity == null) {
                log.info("entrance traceId={} requestId={} outcome=denied status=401", trace, id);
                exchange.getResponse().setStatusCode(HttpStatus.UNAUTHORIZED);
                exchange.getResponse().getHeaders().set(HttpHeaders.WWW_AUTHENTICATE, "Bearer");
                return exchange.getResponse().setComplete();
            }

            var request = exchange.getRequest().mutate().headers(headers -> {
                List.copyOf(headers.keySet()).stream().filter(name -> name.toLowerCase(Locale.ROOT).startsWith("x-mercury-")
                        || List.of("x-user", "x-role", "x-department", "x-user-id", "x-user-role", "x-roles", "x-application", "x-app-id")
                        .contains(name.toLowerCase(Locale.ROOT))).forEach(headers::remove);
                headers.remove(HttpHeaders.AUTHORIZATION);
                if (identity.userId() == null) {
                    headers.set(McpIdentity.KIND_HEADER, "APPLICATION");
                } else {
                    headers.set(McpIdentity.USER_HEADER, identity.userId());
                    headers.set(McpIdentity.DEPARTMENT_HEADER, identity.department());
                }
                headers.set(McpIdentity.APPLICATION_HEADER, identity.application());
                if (!identity.roles().isEmpty()) {
                    headers.set(McpIdentity.ROLES_HEADER, String.join(",", identity.roles()));
                }
                headers.set("X-Mercury-Key", internalKey);
                headers.set(McpIdentity.TRACE_HEADER, trace);
                headers.set(McpIdentity.REQUEST_HEADER, id);
            }).build();

            long begin = System.nanoTime();
            return chain.filter(exchange.mutate().request(request).build())
                    .doFinally(signal -> {
                        if (Boolean.getBoolean("mercury.measure")) {
                            log.info("entrance timing trace={} request={} us={} signal={}", trace, id,
                                    (System.nanoTime() - begin) / 1000, signal);
                        }
                    })
                    .doOnError(error -> log.warn("entrance traceId={} requestId={} outcome=failed error={}",
                            trace, id, error.getClass().getSimpleName()))
                    .onErrorResume(java.net.ConnectException.class, error -> {
                        if (!exchange.getResponse().setStatusCode(HttpStatus.SERVICE_UNAVAILABLE)) {
                            return reactor.core.publisher.Mono.error(error);
                        }
                        return exchange.getResponse().setComplete();
                    })
                    .doOnSuccess(ignored -> log.info("entrance traceId={} requestId={} method={} status={}",
                            trace, id, request.getMethod(), exchange.getResponse().getStatusCode()));
        };
    }
}
