package example.orders;

import demo.mercury.starter.PublicTool;
import demo.mercury.starter.ToolFailure;
import org.springframework.ai.tool.annotation.Tool;
import org.springframework.stereotype.Service;

@Service
public class BatchTools {
    public record Batch(String source, String code) {}

    @PublicTool
    @Tool(description = "Read a synthetic batch.")
    public Batch lookupBatch(String code) {
        if ("business".equals(code)) throw new ToolFailure(ToolFailure.Code.BUSINESS_ERROR);
        return new Batch("b-java-lab", code);
    }

    public static class Broken implements org.springframework.ai.tool.execution.ToolCallResultConverter {
        @Override
        public String convert(Object result, java.lang.reflect.Type type) {
            throw new IllegalArgumentException("fixture");
        }
    }

    @PublicTool
    @Tool(description = "Fail during conversion", resultConverter = Broken.class)
    public String brokenOutput(String code) {
        return code;
    }
}
