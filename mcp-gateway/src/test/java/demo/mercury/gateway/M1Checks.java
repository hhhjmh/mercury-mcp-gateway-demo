package demo.mercury.gateway;

import static demo.mercury.gateway.PhaseOneChecks.check;

import java.time.Duration;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

import com.alibaba.nacos.api.ai.model.mcp.McpServerDetailInfo;
import com.alibaba.nacos.api.ai.model.mcp.McpTool;
import com.alibaba.nacos.api.ai.model.mcp.McpToolSpecification;
import io.modelcontextprotocol.client.McpClient;
import io.modelcontextprotocol.client.transport.HttpClientStreamableHttpTransport;
import io.modelcontextprotocol.spec.McpSchema;

/** 默认检查目录不变量。传入 live 时使用官方 Java Client 走入口，要求四个工具已授权。 */
public final class M1Checks {
    public static void main(String[] args) {
        var ref = new ToolCatalog.ToolRef("alpha", "read");
        var catalog = new ToolCatalog(null, "test", "public", null, null);
        check(!catalog.allows(ref.gatewayName()), "unknown tools closed");
        check(!catalog.asset(ref).equals(catalog.asset(new ToolCatalog.ToolRef("beta", "read"))), "server key");
        check(!new ToolCatalog.ToolRef("alpha_tools", "read").unambiguous(), "left overlap");
        check(!new ToolCatalog.ToolRef("alpha", "tools_read").unambiguous(), "right overlap");
        check(!ToolCatalog.valid("x_tools_y"), "delimiter");
        var server = new McpServerDetailInfo();
        server.setEnabled(true);
        server.setName("alpha");
        server.setProtocol("mcp-streamable");
        var spec = new McpToolSpecification();
        server.setToolSpec(spec);
        var tool = new McpTool();
        tool.setName("read");
        tool.setInputSchema(Map.of("type", "object"));
        spec.setTools(List.of(tool));
        var healthy = new ToolCatalog.Endpoint("127.0.0.1", 7000, true);
        var down = new ToolCatalog.Endpoint("127.0.0.1", 7001, false);
        var state = ToolCatalog.index(server, List.of(healthy, down)).get(ref);
        check(state.routable(), "one healthy");
        var second = new ToolCatalog.Endpoint("127.0.0.1", 7001, true);
        var multi = ToolCatalog.index(server, List.of(healthy, second)).get(ref);
        check(ToolCatalog.choose(state, healthy.ip(), healthy.port()) == 7000, "single local");
        check(ToolCatalog.choose(multi, second.ip(), second.port()) == 7001, "official healthy preference");
        for (var replacement : List.of(List.of(second), List.of(down), List.of(healthy, second),
                List.<ToolCatalog.Endpoint>of())) {
            try {
                ToolCatalog.confirmed(state, ToolCatalog.index(server, replacement).get(ref));
                throw new AssertionError("Stale membership after port change or deregistration");
            } catch (IllegalStateException expected) {
                check("ROUTE_CHANGED".equals(expected.getMessage()), "closed on directory change");
            }
        }
        try {
            ToolCatalog.choose(state, second.ip(), second.port());
            throw new AssertionError("Missing healthy member selected");
        } catch (IllegalStateException expected) {
            check("STALE_ENDPOINT".equals(expected.getMessage()), "do not replay selection");
        }
        try {
            ToolCatalog.confirmed(state, null);
            throw new AssertionError("Unavailable directory accepted");
        } catch (IllegalStateException expected) {
            check("ROUTE_CHANGED".equals(expected.getMessage()), "missing definition");
        }
        for (var blocked : List.of(new ToolCatalog.Endpoint("192.0.2.1", 1234, true),
                new ToolCatalog.Endpoint("127.0.0.1", 0, true), new ToolCatalog.Endpoint("127.0.0.1", 65536, true))) {
            var remote = ToolCatalog.index(server, List.of(blocked)).get(ref);
            check(remote.healthy() && !remote.routable(), "health cannot bypass address constraints");
            var mixed = ToolCatalog.index(server, List.of(blocked, healthy)).get(ref);
            check(mixed.routable(), "mixed pool");
            check(ToolCatalog.choose(ToolCatalog.confirmed(state, mixed), blocked.ip(), blocked.port()) == 7000,
                    "remote or invalid candidate cannot receive context");
        }
        check(!ToolCatalog.index(server, List.of(down)).get(ref).routable(), "no healthy");
        check(state.revision().equals(ToolCatalog.index(server, List.of(healthy)).get(ref).revision()), "repeat");
        tool.setInputSchema(Map.of("type", "object", "required", List.of("id")));
        check(!state.revision().equals(ToolCatalog.index(server, List.of(healthy)).get(ref).revision()), "schema");
        spec.setTools(List.of(tool, tool));
        check(ToolCatalog.index(server, List.of(healthy)).isEmpty(), "duplicate rejected");
        if (args.length > 0 && "live".equals(args[0])) live();
        System.out.println("M1_CHECKS PASS");
    }

    private static void live() {
        String marker = "M1-" + UUID.randomUUID().toString().substring(0, 8);
        var transport = HttpClientStreamableHttpTransport.builder("http://127.0.0.1:8080")
                .endpoint("/mcp").customizeRequest(b -> b.header("Authorization", "Bearer admin-token")).build();
        var expected = Set.of(DemoTools.RESEARCH.gatewayName(), DemoTools.CUSTOMER.gatewayName(),
                "mercury-python-demo_tools_queryOrder", "mercury-python-demo_tools_queryResult");
        try (var client = McpClient.sync(transport).requestTimeout(Duration.ofSeconds(20)).build()) {
            System.out.println("initialize " + client.initialize().protocolVersion());
            var tools = client.listTools().tools();
            var names = tools.stream().map(McpSchema.Tool::name).toList();
            check(names.size() == 4 && new HashSet<>(names).equals(expected), "unique catalog " + names);
            for (var tool : tools) {
                var key = tool.inputSchema().properties().keySet().iterator().next();
                var source = tool.name().split("_tools_")[0];
                var id = marker + "-" + tool.name();
                var result = client.callTool(new McpSchema.CallToolRequest(tool.name(), Map.of(key, id)));
                var text = ((McpSchema.TextContent) result.content().get(0)).text();
                System.out.println(tool.name() + " " + text);
                check(!Boolean.TRUE.equals(result.isError()) && text.contains(id)
                        && text.replace(id, "").contains(source), "incorrect route " + tool.name());
            }
        }
    }
}
