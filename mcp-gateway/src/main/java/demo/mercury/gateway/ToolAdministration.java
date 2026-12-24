package demo.mercury.gateway;

import java.util.HashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;

import com.alibaba.nacos.api.exception.NacosException;
import demo.mercury.permission.ToolAsset;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.http.HttpStatus;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

/** 仅同步技术目录，业务发布由 ADMIN 或本地版本化策略维护。 */
@Service
class ToolAdministration implements ApplicationRunner {
    private static final Logger log = LoggerFactory.getLogger(ToolAdministration.class);

    private final PermissionPolicy policy;
    private final ToolCatalog catalog;
    private final GatewayToolRegistry registry;
    private final Map<ToolCatalog.ToolRef, String> lastFailure = new HashMap<>();

    ToolAdministration(ToolCatalog catalog, GatewayToolRegistry registry, PermissionPolicy policy) {
        this.policy = policy;
        this.catalog = catalog;
        this.registry = registry;
    }

    private Map<ToolCatalog.ToolRef, ToolCatalog.Snapshot> states = new HashMap<>();

    @Override
    public void run(ApplicationArguments args) {
        registry.onChange(this::refresh);
        refresh();
    }

    /** 单写者。全局发现失败时关闭调用入口，按下一次成功的目录重新装载。 */
    @Scheduled(fixedDelayString = "${mercury.mcp.catalog.refresh-ms:3000}")
    void refresh() {
        synchronized (registry) {
            Map<ToolCatalog.ToolRef, ToolCatalog.Snapshot> next;
            try {
                next = catalog.discover();
            } catch (NacosException | RuntimeException e) {
                log.warn("MCP discovery unavailable, closing routes error={}", e.getClass().getSimpleName());
                next = new HashMap<>();
            }
            var keys = new LinkedHashSet<>(states.keySet());
            keys.addAll(next.keySet());
            for (var tool : keys) {
                try {
                    registry.apply(tool, next.get(tool));
                    lastFailure.remove(tool);
                } catch (RuntimeException e) {
                    catalog.allow(tool, false);
                    var prior = lastFailure.put(tool, "GATEWAY_REGISTRY_FAILED");
                    if (!next.containsKey(tool)) next.put(tool, states.get(tool));
                    if (prior == null) log.warn("Failed to sync tool={} error={}",
                            tool.gatewayName(), e.getClass().getSimpleName());
                }
            }
            states = next;
        }
    }

    List<ToolStatus> list() {
        synchronized (registry) {
            var access = policy.access(catalog);
            return states.keySet().stream().map(tool -> view(tool, access)).toList();
        }
    }

    ToolStatus status(String name) {
        synchronized (registry) {
            return view(resolve(name), policy.access(catalog));
        }
    }

    private ToolStatus view(ToolCatalog.ToolRef tool, PermissionPolicy.Access access) {
        var state = states.get(tool);
        boolean registered = registry.contains(tool);
        boolean available = catalog.asset(tool).equals(access.available().get(tool.gatewayName()));
        boolean inSync = state.routable() == registered && registered == available && !lastFailure.containsKey(tool);
        var snapshot = access.snapshot();
        var entry = snapshot.tools().get(tool.gatewayName());
        boolean published = snapshot.valid(access.at()) && entry != null
                && entry.publication().asset().equals(catalog.asset(tool)) && entry.publication().published();
        boolean exposed = published && entry.publication().exposure();
        return new ToolStatus(tool.name(), tool.gatewayName(), tool.server(), state.definition().getDescription(),
                published, exposed, registered, available && exposed, inSync, snapshot.version(),
                lastFailure.getOrDefault(tool, inSync ? "IN_SYNC" : "PENDING"), catalog.asset(tool),
                state.definition().getInputSchema(), state.outputSchema(), state.server().getProtocol(),
                state.instances(), state.healthy(), state.routable(), state.revision());
    }

    private ToolCatalog.ToolRef resolve(String name) {
        var matches = states.keySet().stream()
                .filter(tool -> tool.name().equals(name) || tool.gatewayName().equals(name)).toList();
        if (matches.size() > 1) {
            log.warn("Ambiguous tool name");
            throw new ResponseStatusException(HttpStatus.CONFLICT, "AMBIGUOUS_TOOL");
        }
        if (matches.isEmpty()) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "UNKNOWN_TOOL");
        return matches.get(0);
    }

    record ToolStatus(String toolName, String gatewayToolName, String mcpServer, String description,
                      boolean published, boolean exposed, boolean gatewayRegistered, boolean callable, boolean inSync,
                      long policyVersion, String lastSyncResult, ToolAsset asset,
                      Map<String, Object> inputSchema, com.fasterxml.jackson.databind.JsonNode outputSchema,
                      String protocol, List<ToolCatalog.Endpoint> instances, boolean healthy, boolean routable, String revision) {
    }
}
