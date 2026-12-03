package demo.mercury.gateway;

import java.util.HashMap;
import java.util.List;
import java.util.Map;

import com.alibaba.nacos.api.exception.NacosException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.http.HttpStatus;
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

    @Override
    public void run(ApplicationArguments args) {
        synchronized (registry) {
            for (var tool : ToolCatalog.TOOLS) {
                try {
                    var state = catalog.read(tool);
                    if (state.meta() == null) {
                        persist(tool, state, true);
                    }
                    registry.apply(tool, catalog.read(tool));
                } catch (NacosException | RuntimeException exception) {
                    catalog.allow(tool, false);
                    log.warn("mcp admin bootstrap tool={} outcome=failed error={}", tool.name(),
                            exception.getClass().getSimpleName());
                }
            }
        }
    }

    List<ToolStatus> list() {
        synchronized (registry) {
            return ToolCatalog.TOOLS.stream().map(this::readStatus).toList();
        }
    }

    ToolStatus status(String name) {
        synchronized (registry) {
            return readStatus(resolve(name));
        }
    }

    ToolStatus change(String name, boolean enabled, String actor) {
        var tool = resolve(name);
        synchronized (registry) {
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

            try {
                registry.apply(tool, state);
            } catch (RuntimeException exception) {
                catalog.allow(tool, false);
                throw failed(tool, enabled, actor, "GATEWAY_REGISTRY_FAILED", exception);
            }
            lastFailure.remove(tool);
            log.info("mcp admin actor={} tool={} enabled={} changed={} outcome=success",
                    actor, tool.name(), enabled, changed);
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
            registry.apply(tool, catalog.read(tool));
        } catch (NacosException | RuntimeException exception) {
            catalog.allow(tool, false);
        }
    }

    private ToolStatus readStatus(ToolCatalog.ToolRef tool) {
        try {
            return view(tool, catalog.read(tool));
        } catch (NacosException | RuntimeException exception) {
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "NACOS_READ_FAILED");
        }
    }

    private ToolStatus view(ToolCatalog.ToolRef tool, ToolCatalog.Snapshot state) {
        boolean registered = registry.contains(tool);
        boolean callable = registered && catalog.allows(tool.gatewayName());
        boolean inSync = state.meta() != null && state.enabled() == registered && state.enabled() == callable;
        return new ToolStatus(tool.name(), tool.gatewayName(), tool.server(), state.definition().getDescription(),
                state.enabled(), registered, callable, inSync, state.changedAt(),
                lastFailure.getOrDefault(tool, inSync ? "IN_SYNC" : "PENDING"));
    }

    private ResponseStatusException failed(ToolCatalog.ToolRef tool, boolean enabled, String actor, String reason,
            Exception cause) {
        lastFailure.put(tool, reason);
        log.warn("mcp admin actor={} tool={} enabled={} outcome=failed reason={} error={}",
                actor, tool.name(), enabled, reason, cause.getClass().getSimpleName());
        return new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, reason);
    }

    private ToolCatalog.ToolRef resolve(String name) {
        return ToolCatalog.TOOLS.stream().filter(tool -> tool.name().equals(name) || tool.gatewayName().equals(name))
                .findFirst().orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND, "UNKNOWN_TOOL"));
    }

    record ToolStatus(String toolName, String gatewayToolName, String mcpServer, String description,
                      boolean nacosEnabled, boolean gatewayRegistered, boolean callable, boolean inSync,
                      String lastChangedAt, String lastSyncResult) {
    }
}
