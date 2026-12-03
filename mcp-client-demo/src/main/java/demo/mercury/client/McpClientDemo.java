package demo.mercury.client;

import java.time.Duration;
import java.util.Map;

import io.modelcontextprotocol.client.McpClient;
import io.modelcontextprotocol.client.transport.HttpClientStreamableHttpTransport;
import io.modelcontextprotocol.spec.McpSchema;

public final class McpClientDemo {
    private McpClientDemo() {
    }

    /** 三个参数用于定向调用，包括直接尝试调用列表中不可见的工具。 */
    public static void main(String[] args) {
        if (args.length != 1 && args.length != 3) {
            throw new IllegalArgumentException("Usage: <token> [<tool-name> <sample-id>]");
        }
        var transport = HttpClientStreamableHttpTransport.builder("http://127.0.0.1:8080")
                .endpoint("/mcp")
                .customizeRequest(builder -> builder.header("Authorization", "Bearer " + args[0]))
                .build();
        try (var client = McpClient.sync(transport).requestTimeout(Duration.ofSeconds(20)).build()) {
            var init = client.initialize();
            System.out.println("initialize " + init.serverInfo().name() + " " + init.protocolVersion());
            var tools = client.listTools().tools().stream().map(McpSchema.Tool::name).toList();
            System.out.println("tools/list " + tools);
            if (args.length == 3) {
                System.out.println("tools/call " + client.callTool(request(args[1], args[2])));
                return;
            }
            for (String tool : tools) {
                System.out.println("tools/call " + client.callTool(request(tool, "demo-001")));
            }
        }
    }

    private static McpSchema.CallToolRequest request(String tool, String sampleId) {
        String parameter = switch (tool) {
            case "mercury-research_tools_queryResult" -> "taskId";
            case "mercury-customer_tools_queryCustomer" -> "customerId";
            default -> throw new IllegalArgumentException("Unknown demo tool " + tool);
        };
        return new McpSchema.CallToolRequest(tool, Map.of(parameter, sampleId));
    }
}
