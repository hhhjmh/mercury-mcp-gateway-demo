package example.orders;

import demo.mercury.permission.McpIdentity;
import demo.mercury.starter.DataAccessPolicy;
import demo.mercury.starter.TrustedCallerVerifier;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Profile;
import org.springframework.core.env.Environment;
import org.springframework.util.Assert;

@SpringBootApplication
public class OrderApplication {
    public static void main(String[] args) {
        SpringApplication.run(OrderApplication.class, args);
    }

    @Bean
    DataAccessPolicy orderScope() {
        return (context, arguments) -> "queryOrder".equals(context.toolName())
                && "order-demo".equals(context.identity().application())
                && "DEMO-1".equals(arguments.path("orderId").textValue());
    }

    /** 只用于本机无注册中心的合成数据演示，所有请求使用同一个固定应用。 */
    @Bean
    @Profile("local-simulation")
    TrustedCallerVerifier simulation(Environment env) {
        Assert.isTrue("127.0.0.1".equals(env.getProperty("server.address"))
                && !env.getProperty("spring.ai.alibaba.mcp.nacos.register.enabled", Boolean.class, true),
                "Simulation requires loopback and disabled registration");
        return (exchange, request) -> new TrustedCallerVerifier.Caller("mercury-gateway",
                McpIdentity.applicationOnly("order-demo"), null);
    }
}
