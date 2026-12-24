package demo.mercury.research;

import demo.mercury.starter.PublicTool;
import org.springframework.ai.tool.annotation.Tool;
import org.springframework.stereotype.Service;

@Service
public class ResearchTools {
    @PublicTool
    @Tool(description = "查询模拟研发任务")
    public String queryResult(String taskId) {
        return "mercury-research taskId=" + taskId + " status=COMPLETED";
    }
}
