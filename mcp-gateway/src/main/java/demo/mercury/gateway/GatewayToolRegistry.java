package demo.mercury.gateway;

import java.util.HashMap;
import java.util.Map;

import com.alibaba.cloud.ai.mcp.gateway.core.McpGatewayToolDefinition;
import com.alibaba.cloud.ai.mcp.gateway.core.McpGatewayToolManager;
import io.modelcontextprotocol.server.McpServerFeatures.SyncToolSpecification;

import io.modelcontextprotocol.server.McpSyncServer;
import org.springframework.stereotype.Component;

/** 串行执行管理请求与官方轮询对注册表的修改。 */
@Component
class GatewayToolRegistry implements McpGatewayToolManager {
    private final McpSyncServer server;
    private final ToolCatalog catalog;
    private final DownstreamCalls calls;

    GatewayToolRegistry(McpSyncServer server, ToolCatalog catalog, DownstreamCalls calls) {
        this.server = server;
        this.catalog = catalog;
        this.calls = calls;
    }

    private final Map<ToolCatalog.ToolRef, String> installed = new HashMap<>();

    // 官方 watcher 只关注配置的服务名。若收到回调，仅触发重新读取，避免安装过期定义。
    private Runnable reconcile;

    synchronized void onChange(Runnable reconcile) {
        this.reconcile = reconcile;
    }

    @Override
    public synchronized void addTool(McpGatewayToolDefinition definition) {
        if (reconcile != null) reconcile.run();
    }

    @Override
    public synchronized void removeTool(String name) {
        if (reconcile != null) reconcile.run();
    }

    boolean contains(ToolCatalog.ToolRef tool) {
        return server.listTools().stream().anyMatch(item -> tool.gatewayName().equals(item.name()));
    }

    synchronized void apply(ToolCatalog.ToolRef tool, ToolCatalog.Snapshot state) {
        boolean enabled = state != null && state.routable();
        boolean present = contains(tool);
        if (!enabled && !present) {
            installed.remove(tool);
            catalog.allow(tool, false);
            return;
        }
        if (enabled && present && state.revision().equals(installed.get(tool))) {
            if (!catalog.allows(tool.gatewayName())) catalog.allow(tool, true);
            return;
        }
        catalog.allow(tool, false);
        if (present) server.removeTool(tool.gatewayName());
        installed.remove(tool);
        if (enabled) {
            var definition = GatewayResults.definition(tool, state);
            server.addTool(SyncToolSpecification.builder().tool(definition)
                    .callHandler((exchange, request) -> calls.invoke(state, catalog.asset(tool),
                            definition.outputSchema(), exchange, request)).build());
        }
        if (contains(tool) != enabled) throw new IllegalStateException("Gateway registry did not converge");
        if (enabled) {
            installed.put(tool, state.revision());
            catalog.allow(tool, true);
        }
    }
}
