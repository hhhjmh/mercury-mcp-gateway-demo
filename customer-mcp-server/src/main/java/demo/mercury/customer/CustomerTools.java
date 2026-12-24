package demo.mercury.customer;

import demo.mercury.starter.PublicTool;
import org.springframework.ai.tool.annotation.Tool;
import org.springframework.stereotype.Service;

@Service
public class CustomerTools {
    @PublicTool
    @Tool(description = "查询模拟客户")
    public String queryCustomer(String customerId) {
        return "mercury-customer customerId=" + customerId + " name=DEMO-CUSTOMER";
    }
}
