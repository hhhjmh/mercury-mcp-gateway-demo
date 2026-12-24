package example.orders;

import demo.mercury.starter.PublicTool;
import org.springframework.ai.tool.annotation.Tool;
import org.springframework.stereotype.Service;

@Service
public class OrderTools {
    public record Order(String orderId, String status, String source) {}
    public record StatusQuery(String language) {}
    public record Status(String code, String label) {}

    @Tool(description = "Query a synthetic order by ID.")
    public Order queryOrder(String orderId) {
        return new Order(orderId, "SHIPPED", "mercury-orders");
    }

    @PublicTool
    @Tool(description = "Describe the public shipped status in English or Chinese.")
    public Status describeStatus(StatusQuery query) {
        return new Status("SHIPPED", "zh".equals(query.language()) ? "已发货" : "Shipped");
    }
}
