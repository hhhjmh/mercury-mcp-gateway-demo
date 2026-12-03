package demo.mercury.gateway;

import java.time.Instant;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

import com.alibaba.cloud.ai.mcp.nacos.service.NacosMcpOperationService;
import com.alibaba.nacos.api.ai.model.mcp.McpEndpointSpec;
import com.alibaba.nacos.api.ai.model.mcp.McpServerDetailInfo;
import com.alibaba.nacos.api.ai.model.mcp.McpTool;
import com.alibaba.nacos.api.ai.model.mcp.McpToolMeta;
import com.alibaba.nacos.api.exception.NacosException;
import org.springframework.stereotype.Component;

/** 已纳入管理的 Demo 工具与 Nacos 持久状态。 */
@Component
class ToolCatalog {
    static final ToolRef RESEARCH = new ToolRef("mercury-research", "queryResult");
    static final ToolRef CUSTOMER = new ToolRef("mercury-customer", "queryCustomer");
    static final List<ToolRef> TOOLS = List.of(RESEARCH, CUSTOMER);
    private static final String CHANGED_AT = "mercury.stateChangedAt";

    private final NacosMcpOperationService nacos;
    private final Set<String> blocked = ConcurrentHashMap.newKeySet();

    ToolCatalog(NacosMcpOperationService nacos) {
        this.nacos = nacos;
        TOOLS.forEach(tool -> blocked.add(tool.gatewayName()));
    }

    boolean allows(String name) {
        return !blocked.contains(name);
    }

    void allow(ToolRef tool, boolean allow) {
        if (allow) {
            blocked.remove(tool.gatewayName());
        } else {
            blocked.add(tool.gatewayName());
        }
    }

    Snapshot read(ToolRef tool) throws NacosException {
        var server = nacos.getServerDetail(tool.server());
        if (server == null || server.getToolSpec() == null || server.getToolSpec().getTools() == null) {
            throw new IllegalStateException("Nacos tool catalog unavailable");
        }
        var spec = server.getToolSpec();
        McpTool definition = spec.getTools().stream().filter(item -> tool.name().equals(item.getName()))
                .findFirst().orElseThrow(() -> new IllegalStateException("Tool missing from Nacos"));
        var metadata = spec.getToolsMeta();
        return new Snapshot(server, definition, metadata == null ? null : metadata.get(tool.name()));
    }

    void write(ToolRef tool, Snapshot snapshot, boolean enabled) throws NacosException {
        var server = snapshot.server();
        var spec = server.getToolSpec();
        var metadata = spec.getToolsMeta() == null ? new HashMap<String, McpToolMeta>()
                : new HashMap<>(spec.getToolsMeta());
        var oldMeta = snapshot.meta();
        var newMeta = new McpToolMeta();
        var context = oldMeta == null || oldMeta.getInvokeContext() == null ? new HashMap<String, String>()
                : new HashMap<>(oldMeta.getInvokeContext());
        if (snapshot.enabled() != enabled) {
            context.put(CHANGED_AT, Instant.now().toString());
        }
        newMeta.setInvokeContext(context);
        newMeta.setTemplates(oldMeta == null ? null : oldMeta.getTemplates());
        newMeta.setEnabled(enabled);
        metadata.put(tool.name(), newMeta);
        spec.setToolsMeta(metadata);

        var serviceRef = server.getRemoteServerConfig().getServiceRef();
        var endpoint = new McpEndpointSpec();
        endpoint.setType("REF");
        endpoint.setData(new HashMap<>(Map.of(
                "namespaceId", serviceRef.getNamespaceId(),
                "groupName", serviceRef.getGroupName(),
                "serviceName", serviceRef.getServiceName())));
        if (!nacos.updateMcpServer(tool.server(), server, spec, endpoint)) {
            throw new IllegalStateException("Nacos did not confirm update");
        }
    }

    record ToolRef(String server, String name) {
        String gatewayName() {
            return server + "_tools_" + name;
        }
    }

    record Snapshot(McpServerDetailInfo server, McpTool definition, McpToolMeta meta) {
        boolean enabled() {
            return meta == null || meta.isEnabled();
        }

        String changedAt() {
            var context = meta == null ? null : meta.getInvokeContext();
            return context == null ? null : context.get(CHANGED_AT);
        }
    }
}
