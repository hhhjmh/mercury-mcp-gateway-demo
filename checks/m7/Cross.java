import com.fasterxml.jackson.databind.ObjectMapper;
import io.modelcontextprotocol.client.McpClient;
import io.modelcontextprotocol.client.transport.HttpClientStreamableHttpTransport;
import io.modelcontextprotocol.spec.McpSchema;
import java.time.Duration;
import java.util.Map;

public class Cross {
    public static void main(String[] args) throws Exception {
        var transport = HttpClientStreamableHttpTransport.builder("http://127.0.0.1:8080")
                .endpoint("/mcp").customizeRequest(b -> b.header("Authorization", "Bearer order-user-token")).build();
        var client = McpClient.sync(transport).requestTimeout(Duration.ofSeconds(20)).build();
        try {
            var version = client.initialize().protocolVersion();
            var tools = client.listTools().tools();
            for (String name : args) {
                var item = tools.stream().filter(tool -> tool.name().equals(name)).findFirst().orElseThrow();
                var result = client.callTool(new McpSchema.CallToolRequest(name, Map.of("orderId", "DEMO-1")));
                System.out.println("CROSS " + new ObjectMapper().writeValueAsString(Map.of(
                        "name", name, "protocol", version, "inputSchema", item.inputSchema(),
                        "outputSchema", item.outputSchema(), "meta", result.meta(),
                        "isError", result.isError(), "structuredContent", result.structuredContent())));
            }
        } finally {
            if (!client.closeGracefully()) throw new AssertionError("MCP close failed");
        }
    }
}
