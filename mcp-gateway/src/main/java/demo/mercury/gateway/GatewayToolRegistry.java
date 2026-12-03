package demo.mercury.gateway;

import com.alibaba.cloud.ai.mcp.gateway.core.McpGatewayToolDefinition;
import com.alibaba.cloud.ai.mcp.gateway.core.McpGatewayToolManager;
import com.alibaba.cloud.ai.mcp.gateway.nacos.definition.NacosMcpGatewayToolDefinition;
import com.alibaba.cloud.ai.mcp.gateway.nacos.provider.NacosMcpSyncGatewayToolsProvider;
import com.alibaba.nacos.api.exception.NacosException;
import io.modelcontextprotocol.server.McpSyncServer;
import org.springframework.stereotype.Component;

/** 串行执行管理请求与官方轮询对注册表的修改。 */
@Component
class GatewayToolRegistry implements McpGatewayToolManager {
    private final McpSyncServer server;
    private final ToolCatalog catalog;
    private final NacosMcpSyncGatewayToolsProvider delegate;

    GatewayToolRegistry(McpSyncServer server, ToolCatalog catalog) {
        this.server = server;
        this.catalog = catalog;
        this.delegate = new NacosMcpSyncGatewayToolsProvider(server);
    }

    @Override
    public synchronized void addTool(McpGatewayToolDefinition definition) {
        var managed = managedTool(definition.name());
        if (managed == null) {
            delegate.addTool(definition);
        } else {
            applyLatest(managed);
        }
    }

    @Override
    public synchronized void removeTool(String name) {
        var managed = managedTool(name);
        if (managed == null) {
            delegate.removeTool(name);
        } else {
            applyLatest(managed);
        }
    }

    boolean contains(ToolCatalog.ToolRef tool) {
        return server.listTools().stream().anyMatch(item -> tool.gatewayName().equals(item.name()));
    }

    synchronized void apply(ToolCatalog.ToolRef tool, ToolCatalog.Snapshot state) {
        boolean enabled = state.enabled();
        catalog.allow(tool, false);
        if (contains(tool) != enabled) {
            if (enabled) {
                delegate.addTool(NacosMcpGatewayToolDefinition.builder()
                        .name(tool.gatewayName())
                        .description(state.definition().getDescription())
                        .inputSchema(state.definition().getInputSchema())
                        .protocol(state.server().getProtocol())
                        .remoteServerConfig(state.server().getRemoteServerConfig())
                        .toolsMeta(state.meta())
                        .build());
            } else {
                delegate.removeTool(tool.gatewayName());
            }
        }
        if (contains(tool) != enabled) {
            throw new IllegalStateException("Gateway registry did not converge");
        }
        catalog.allow(tool, enabled);
    }

    private void applyLatest(ToolCatalog.ToolRef tool) {
        try {
            // 轮询可能早于管理事务读取旧值，持锁后重读 Nacos，避免旧值覆盖新状态。
            apply(tool, catalog.read(tool));
        } catch (NacosException exception) {
            throw new IllegalStateException("Cannot reconcile Gateway registry from Nacos", exception);
        }
    }

    private ToolCatalog.ToolRef managedTool(String gatewayName) {
        return ToolCatalog.TOOLS.stream().filter(tool -> tool.gatewayName().equals(gatewayName))
                .findFirst().orElse(null);
    }
}
