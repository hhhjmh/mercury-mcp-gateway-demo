package demo.mercury.admin;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Collections;

import jakarta.servlet.Filter;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.context.annotation.Bean;
import org.springframework.util.Assert;

@SpringBootApplication
public class AdminServerApplication {
    public static void main(String[] args) {
        SpringApplication.run(AdminServerApplication.class, args);
    }

    @Bean
    FilterRegistrationBean<Filter> policyAuthentication(@Value("${mercury.admin.token}") String token,
            @Value("${mercury.admin.pull-key}") String pullKey) {
        Assert.hasText(token, "MERCURY_ADMIN_TOKEN is required");
        Assert.hasText(pullKey, "MERCURY_ADMIN_PULL_KEY is required");
        Assert.isTrue(!token.equals(pullKey), "Management token and pull key must be distinct");
        byte[] admin = bearer(token);
        byte[] internal = bearer(pullKey);
        var filter = new FilterRegistrationBean<Filter>((request, response, chain) -> {
            var http = (HttpServletRequest) request;
            var credentials = Collections.list(http.getHeaders("Authorization"));
            byte[] expected = http.getServletPath().startsWith("/internal/") ? internal : admin;
            if (credentials.size() != 1 || !MessageDigest.isEqual(expected,
                    credentials.get(0).getBytes(StandardCharsets.UTF_8))) {
                var result = (HttpServletResponse) response;
                result.setHeader("WWW-Authenticate", "Bearer");
                result.sendError(401);
                return;
            }
            chain.doFilter(request, response);
        });
        filter.addUrlPatterns("/api/admin/*", "/internal/permissions/*");
        return filter;
    }

    private static byte[] bearer(String secret) {
        return ("Bearer " + secret).getBytes(StandardCharsets.UTF_8);
    }
}
