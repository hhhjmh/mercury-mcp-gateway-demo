package demo.mercury.admin;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.UUID;

import jakarta.servlet.Filter;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.context.annotation.Bean;
import org.springframework.core.env.Environment;
import org.springframework.util.Assert;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestAttribute;
import org.springframework.web.bind.annotation.RestController;

@SpringBootApplication
@RestController
public class AdminServerApplication {
    public static void main(String[] args) {
        SpringApplication.run(AdminServerApplication.class, args);
    }

    @GetMapping("/api/admin/me")
    AdminActor me(@RequestAttribute AdminActor actor) { return actor; }

    @Bean
    @ConditionalOnProperty(name = "mercury.admin.identity-source", havingValue = "MOCK")
    AdminIdentitySource mockManagers(Environment env) {
        var actors = new LinkedHashMap<String, AdminActor>();
        String platform = env.getRequiredProperty("mercury.admin.token");
        Assert.hasText(platform, "MERCURY_ADMIN_TOKEN required");
        actors.put(platform, new AdminActor("platform", "platform", AdminActor.Role.PLATFORM));
        for (String dept : java.util.List.of("research", "customer")) {
            for (var role : AdminActor.Role.values()) {
                if (role == AdminActor.Role.PLATFORM) continue;
                String token = env.getProperty("MERCURY_" + dept.toUpperCase(java.util.Locale.ROOT) + "_" + role + "_TOKEN", "");
                if (!token.isBlank()) {
                    var actor = new AdminActor(dept + "-" + role, dept, role);
                    Assert.isNull(actors.put(token, actor), "Duplicate management credential");
                }
            }
        }
        for (String credential : actors.keySet()) {
            Assert.isTrue(!credential.equals(env.getProperty("mercury.admin.pull-key"))
                    && !credential.equals(env.getProperty("mercury.admin.gateway-key"))
                    && !credential.equals(env.getProperty("MERCURY_INTERNAL_KEY"))
                    && !credential.matches("(research|customer|admin|application|order-[a-z]+)-token"),
                    "Use independent management credentials");
        }
        return header -> {
            for (var entry : actors.entrySet()) {
                if (matches(header, entry.getKey())) return entry.getValue();
            }
            return null;
        };
    }

    @Bean
    FilterRegistrationBean<Filter> policyAuthentication(AdminIdentitySource source, ManagementAudit audit,
            @Value("${mercury.admin.pull-key}") String pullKey,
            @Value("${mercury.admin.gateway-key}") String catalogKey,
            @Value("${MERCURY_INTERNAL_KEY:}") String internalKey) {
        Assert.hasText(pullKey, "MERCURY_ADMIN_PULL_KEY required");
        Assert.isTrue(!pullKey.matches("(research|customer|admin|application|order-[a-z]+)-token")
                && !pullKey.equals(internalKey) && !pullKey.equals(catalogKey), "Use independent service credentials");
        var filter = new FilterRegistrationBean<Filter>((request, response, chain) -> {
            var http = (HttpServletRequest) request;
            var result = (HttpServletResponse) response;
            result.setHeader("Cache-Control", "no-store");
            String id = UUID.randomUUID().toString();
            http.setAttribute("requestId", id);
            result.setHeader("X-Request-Id", id);
            var credentials = Collections.list(http.getHeaders("Authorization"));
            String header = credentials.size() == 1 ? credentials.get(0) : "";
            boolean internal = http.getRequestURI().equals(http.getContextPath() + "/internal/permissions/current");
            if (internal) {
                if ("GET".equals(http.getMethod()) && matches(header, pullKey)) {
                    chain.doFilter(request, response);
                    return;
                }
            } else if (!header.isBlank() && !matches(header, pullKey)) {
                var actor = source.authenticate(header);
                if (actor != null) {
                    http.setAttribute("actor", actor);
                    boolean finished = false;
                    try {
                        chain.doFilter(request, response);
                        finished = true;
                    } finally {
                        if (!finished || result.getStatus() >= 400) audit.failure(http, finished ? result.getStatus() : 500);
                    }
                    return;
                }
            }
            result.setHeader("WWW-Authenticate", "Bearer");
            result.setStatus(401);
            audit.failure(http, 401);
        });
        filter.addUrlPatterns("/*");
        return filter;
    }

    private static boolean matches(String header, String secret) {
        return MessageDigest.isEqual(("Bearer " + secret).getBytes(StandardCharsets.UTF_8),
                header.getBytes(StandardCharsets.UTF_8));
    }
}
