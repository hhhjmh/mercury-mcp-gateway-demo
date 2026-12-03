package demo.mercury.research;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.ai.tool.ToolCallbackProvider;
import org.springframework.ai.tool.annotation.Tool;
import org.springframework.ai.tool.method.MethodToolCallbackProvider;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.annotation.Bean;

@SpringBootApplication
public class ResearchApplication {
    private static final Logger log = LoggerFactory.getLogger(ResearchApplication.class);

    public static void main(String[] args) {
        SpringApplication.run(ResearchApplication.class, args);
    }

    @Bean
    ToolCallbackProvider researchTools() {
        return MethodToolCallbackProvider.builder().toolObjects(new Tools()).build();
    }

    /** 业务进程独立处理调用并留下可核对的执行日志。 */
    public static class Tools {
        @Tool(description = "查询模拟研发任务")
        public String queryResult(String taskId) {
            log.info("business service=mercury-research tool=queryResult id={}", taskId);
            return "mercury-research taskId=" + taskId + " status=COMPLETED";
        }
    }
}
