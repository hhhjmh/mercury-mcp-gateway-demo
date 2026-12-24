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
        if (args.length != 1 && args.length != 3 && args.length != 4) {
            throw new IllegalArgumentException("Usage: <token> [<tool-name> <sample-id> [parameter]]");
        }
        var transport = HttpClientStreamableHttpTransport.builder("http://127.0.0.1:8080")
                .endpoint("/mcp")
                .customizeRequest(builder -> builder.header("Authorization", "Bearer " + args[0]))
                .build();
        try (var client = McpClient.sync(transport).requestTimeout(Duration.ofSeconds(20)).build()) {
            var init = client.initialize();
            System.out.println("initialize " + init.serverInfo().name() + " " + init.protocolVersion());
            var tools = client.listTools().tools();
            System.out.println("tools/list " + tools.stream().map(McpSchema.Tool::name).toList());
            if (args.length == 4) {
                // 显式参数名支持对不可见工具的直调拒绝测试。
                System.out.println("tools/call " + client.callTool(
                        new McpSchema.CallToolRequest(args[1], Map.of(args[3], args[2]))));
                return;
            }
            for (var tool : tools) {
                if (args.length == 3 && !tool.name().equals(args[1])) continue;
                var properties = tool.inputSchema().properties();
                if (properties.size() != 1) {
                    System.out.println("Skipping non-demo schema " + tool.name());
                    continue;
                }
                String parameter = properties.keySet().iterator().next();
                String id = args.length == 3 ? args[2] : "demo-001";
                System.out.println("tools/call " + tool.name() + " " + client.callTool(
                        new McpSchema.CallToolRequest(tool.name(), Map.of(parameter, id))));
                if (args.length == 3) return;
            }
            if (args.length == 3) {
                // 客户端看不到 Schema 时也向 Gateway 发出真实请求，由网关决定是否拒绝。
                System.out.println("tools/call " + client.callTool(new McpSchema.CallToolRequest(args[1], Map.of())));
            }
        }
    }
}
