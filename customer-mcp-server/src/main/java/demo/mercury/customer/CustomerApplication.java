package demo.mercury.customer;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.ai.tool.ToolCallbackProvider;
import org.springframework.ai.tool.annotation.Tool;
import org.springframework.ai.tool.method.MethodToolCallbackProvider;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.annotation.Bean;

@SpringBootApplication
public class CustomerApplication {
    private static final Logger log = LoggerFactory.getLogger(CustomerApplication.class);

    public static void main(String[] args) {
        SpringApplication.run(CustomerApplication.class, args);
    }

    @Bean
    ToolCallbackProvider customerTools() {
        return MethodToolCallbackProvider.builder().toolObjects(new Tools()).build();
    }

    /** 业务进程独立处理调用并留下可核对的执行日志。 */
    public static class Tools {
        @Tool(description = "查询模拟客户")
        public String queryCustomer(String customerId) {
            log.info("business service=mercury-customer tool=queryCustomer id={}", customerId);
            return "mercury-customer customerId=" + customerId + " name=DEMO-CUSTOMER";
        }
    }
}
