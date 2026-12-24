package demo.mercury.gateway;

import java.util.HashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;

import com.alibaba.nacos.api.exception.NacosException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.http.HttpStatus;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

/** 先持久化并回读，再更新运行时注册表。所有写入与轮询共用注册表锁。 */
@Service
class ToolAdministration implements ApplicationRunner {
    private static final Logger log = LoggerFactory.getLogger(ToolAdministration.class);

    private final ToolCatalog catalog;
    private final GatewayToolRegistry registry;
    private final Map<ToolCatalog.ToolRef, String> lastFailure = new HashMap<>();

    ToolAdministration(ToolCatalog catalog, GatewayToolRegistry registry) {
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
                    lastFailure.put(tool, "GATEWAY_REGISTRY_FAILED");
                    if (!next.containsKey(tool)) next.put(tool, states.get(tool));
                    log.warn("Failed to sync tool={} error={}", tool.gatewayName(), e.getClass().getSimpleName());
                }
            }
            states = next;
        }
    }

    List<ToolStatus> list() {
        synchronized (registry) {
            return states.keySet().stream().map(this::readStatus).toList();
        }
    }

    ToolStatus status(String name) {
        synchronized (registry) {
            return readStatus(resolve(name));
        }
    }

    ToolStatus change(String name, boolean enabled, String actor) {
        synchronized (registry) {
            var tool = resolve(name);
            ToolCatalog.Snapshot state;
            try {
                state = catalog.read(tool);
            } catch (NacosException | RuntimeException exception) {
                throw failed(tool, enabled, actor, "NACOS_READ_FAILED", exception);
            }

            boolean changed = state.meta() == null || state.enabled() != enabled;
            if (changed) {
                catalog.allow(tool, false);
                try {
                    state = persist(tool, state, enabled);
                } catch (NacosException | RuntimeException exception) {
                    recoverGate(tool);
                    throw failed(tool, enabled, actor, "NACOS_UPDATE_FAILED", exception);
                }
            }

            states.put(tool, state);
            try {
                registry.apply(tool, state);
            } catch (RuntimeException exception) {
                catalog.allow(tool, false);
                throw failed(tool, enabled, actor, "GATEWAY_REGISTRY_FAILED", exception);
            }
            lastFailure.remove(tool);
            log.info("mcp admin actor={} tool={} enabled={} changed={} outcome=success",
                    actor, tool.gatewayName(), enabled, changed);
            return view(tool, state);
        }
    }

    private ToolCatalog.Snapshot persist(ToolCatalog.ToolRef tool, ToolCatalog.Snapshot state, boolean enabled)
            throws NacosException {
        catalog.write(tool, state, enabled);
        var confirmed = catalog.read(tool);
        if (confirmed.meta() == null || confirmed.enabled() != enabled) {
            throw new IllegalStateException("Nacos read-back did not match requested state");
        }
        return confirmed;
    }

    private void recoverGate(ToolCatalog.ToolRef tool) {
        try {
            var latest = catalog.read(tool);
            states.put(tool, latest);
            registry.apply(tool, latest);
        } catch (NacosException | RuntimeException exception) {
            catalog.allow(tool, false);
        }
    }

    private ToolStatus readStatus(ToolCatalog.ToolRef tool) {
        return view(tool, states.get(tool));
    }

    private ToolStatus view(ToolCatalog.ToolRef tool, ToolCatalog.Snapshot state) {
        boolean registered = registry.contains(tool);
        boolean callable = registered && catalog.allows(tool.gatewayName());
        boolean inSync = state.routable() == registered && state.routable() == callable && !lastFailure.containsKey(tool);
        return new ToolStatus(tool.name(), tool.gatewayName(), tool.server(), state.definition().getDescription(),
                state.enabled(), registered, callable, inSync, state.changedAt(),
                lastFailure.getOrDefault(tool, inSync ? "IN_SYNC" : "PENDING"), catalog.asset(tool),
                state.definition().getInputSchema(), state.outputSchema(), state.server().getProtocol(),
                state.instances(), state.healthy(), state.revision());
    }

    private ResponseStatusException failed(ToolCatalog.ToolRef tool, boolean enabled, String actor, String reason,
            Exception cause) {
        lastFailure.put(tool, reason);
        log.warn("mcp admin actor={} tool={} enabled={} outcome=failed reason={} error={}",
                actor, tool.gatewayName(), enabled, reason, cause.getClass().getSimpleName());
        return new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, reason);
    }

    private ToolCatalog.ToolRef resolve(String name) {
        var matches = states.keySet().stream()
                .filter(tool -> tool.name().equals(name) || tool.gatewayName().equals(name)).toList();
        if (matches.size() > 1) {
            log.warn("Ambiguous tool name={}", name);
            throw new ResponseStatusException(HttpStatus.CONFLICT, "AMBIGUOUS_TOOL");
        }
        if (matches.isEmpty()) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "UNKNOWN_TOOL");
        return matches.get(0);
    }

    record ToolStatus(String toolName, String gatewayToolName, String mcpServer, String description,
                      boolean nacosEnabled, boolean gatewayRegistered, boolean callable, boolean inSync,
                      String lastChangedAt, String lastSyncResult, ToolCatalog.Asset asset,
                      Map<String, Object> inputSchema, com.fasterxml.jackson.databind.JsonNode outputSchema,
                      String protocol, List<ToolCatalog.Endpoint> instances, boolean healthy, String revision) {
    }
}
