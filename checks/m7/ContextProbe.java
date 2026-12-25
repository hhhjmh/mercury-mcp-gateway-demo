package m7.fixture;

import com.fasterxml.jackson.databind.ObjectMapper;
import demo.mercury.permission.GatewayToken;
import demo.mercury.starter.DataAccessPolicy;
import demo.mercury.starter.InvocationContext;
import demo.mercury.starter.TrustedCallerVerifier;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;
import org.springframework.ai.chat.model.ToolContext;
import org.springframework.ai.tool.annotation.Tool;
import org.springframework.beans.factory.config.BeanPostProcessor;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.annotation.Bean;

/** Attest only after the Starter verifier succeeds. Never send claims back to MCP clients. */
@SpringBootApplication(proxyBeanMethods=false)
public class ContextProbe {
    public static void main(String[] args) { SpringApplication.run(ContextProbe.class, args); }

    // Resolve configuration only. Never open a wildcard listener.
    public static class Binding {
        public static void main(String[] args) throws Exception {
            for (String address : List.of("", "127.0.0.1", "0.0.0.0")) {
                var env = new org.springframework.core.env.StandardEnvironment();
                env.getPropertySources().remove("systemEnvironment");
                env.getPropertySources().remove("systemProperties");
                if (!address.isEmpty()) env.getPropertySources().addFirst(
                        new org.springframework.core.env.MapPropertySource("test", Map.of("server.address", address)));
                new demo.mercury.starter.ServerDefaults().postProcessEnvironment(env, null);
                var properties = new org.springframework.boot.autoconfigure.web.ServerProperties();
                org.springframework.boot.context.properties.bind.Binder.get(env).bind("server",
                        org.springframework.boot.context.properties.bind.Bindable.ofInstance(properties));
                String bound = properties.getAddress() == null ? "" : properties.getAddress().getHostAddress();
                if (!bound.equals(address)) throw new AssertionError("binding changed");
                System.out.println("ADDRESS " + (bound.isEmpty() ? "unspecified" : bound));
            }
        }
    }

    @Bean DataAccessPolicy scope() {
        return (ctx, args) -> ctx.toolName().equals("observe") &&
                Set.of("mercury-demo", "order-demo", "other-demo").contains(ctx.identity().application());
    }

    private static String digest(Object value) throws Exception {
        return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                .digest(String.valueOf(value).getBytes(StandardCharsets.UTF_8))).substring(0, 16);
    }

    private static void capture(String layer, Map<String, Object> fields) throws Exception {
        var mapper = new ObjectMapper();
        var row = new TreeMap<String, Object>();
        for (var e : fields.entrySet()) {
            var v = e.getValue();
            if (v instanceof Collection<?> roles) {
                v = String.join(",", roles.stream().map(Object::toString).sorted().toList());
            }
            row.put(e.getKey(), v instanceof Number ? v : digest(v));
        }
        System.out.println("OBS " + layer + " " + mapper.writeValueAsString(row));
    }

    @Bean static BeanPostProcessor observer() {
        return new BeanPostProcessor() {
            @Override public Object postProcessAfterInitialization(Object bean, String name) {
                if (!(bean instanceof TrustedCallerVerifier verifier)) return bean;
                return (TrustedCallerVerifier) (exchange, request) -> {
                    var caller = verifier.verify(exchange, request);
                    if (caller == null) return null;
                    try {
                        var token = (String) request.meta().get(GatewayToken.FIELD);
                        var payload = Base64.getUrlDecoder().decode(token.split("\\.")[1]);
                        capture("claims", new ObjectMapper().readValue(payload, new com.fasterxml.jackson.core.type.TypeReference<Map<String,Object>>() {}));
                        return caller;
                    } catch (Exception e) { throw new IllegalStateException("fixture observation failed"); }
                };
            }
        };
    }

    @Tool(description = "Confirm a synthetic call")
    public String observe(ToolContext tool) throws Exception {
        var c = InvocationContext.from(tool);
        var id = c.identity();
        Map<String,Object> fields = new HashMap<>(Map.of(
                "iss", c.serviceId(), "applicationId", id.application(), "toolName", c.toolName(),
                "traceId", c.traceId(), "requestId", c.requestId(), "parentRequestId", c.parentRequestId(),
                "policyVersion", c.policyVersion(), "roles", id.roles()));
        if (id.userId() != null) {
            fields.put("userId", id.userId());
            fields.put("departmentId", id.department());
        } else if (id.department() != null) throw new AssertionError();
        capture("context", fields);
        return "confirmed";
    }
}
