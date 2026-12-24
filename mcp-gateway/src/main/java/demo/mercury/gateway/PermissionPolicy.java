package demo.mercury.gateway;

import java.time.Instant;
import java.util.HashMap;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.atomic.AtomicReference;

import demo.mercury.permission.McpIdentity;
import demo.mercury.permission.PermissionConfig;
import demo.mercury.permission.ToolPermissionConfig;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

/** 每次请求使用同一个完整策略快照，更新失败时保留已生效版本。 */
@Component
final class PermissionPolicy {
    private static final Logger log = LoggerFactory.getLogger(PermissionPolicy.class);
    static final Set<String> IDENTITIES = Set.of("research", "customer", "admin");
    private final PermissionProvider provider;
    private final String namespace;
    private final String mode;
    private final AtomicReference<Snapshot> current = new AtomicReference<>();
    private String lastFailure;

    PermissionPolicy(PermissionProvider provider,
            @Value("${spring.ai.alibaba.mcp.nacos.namespace:public}") String namespace,
            @Value("${mercury.mcp.permission.mode:XINGYUN}") String mode) {
        this.provider = provider;
        this.namespace = namespace;
        this.mode = mode;
        if ("ADMIN".equals(mode)) {
            current.set(new Snapshot(null, Map.of()));
            log.info("mercury policy event=waiting_for_admin version=0");
        } else {
            activate(compile(provider.load()));
        }
    }

    Snapshot current() {
        return current.get();
    }

    synchronized Status status() {
        long version = current().version();
        return new Status(mode, namespace, version, lastFailure != null ? lastFailure : version == 0 ? "WAITING" : "IN_SYNC");
    }

    record Status(String mode, String namespace, long loadedVersion, String syncResult) {}

    @Scheduled(fixedDelayString = "${mercury.mcp.permission.refresh-ms:100}")
    synchronized void refresh() {
        try {
            PermissionConfig next = provider.load();
            Snapshot previous = current();
            if (next.version() > previous.version()) {
                activate(compile(next));
            } else if (next.version() < previous.version()) {
                reject("NON_ADVANCING_VERSION");
                return;
            } else if (!next.equals(previous.config())) {
                reject("VERSION_CONTENT_CONFLICT");
                return;
            } else if (lastFailure != null) {
                log.info("mercury policy event=source_recovered version={}", previous.version());
            }
            lastFailure = null;
        } catch (IllegalArgumentException exception) {
            reject(exception.getMessage() == null ? "INVALID_POLICY" : exception.getMessage());
        }
    }

    private Snapshot compile(PermissionConfig config) {
        Map<String, ToolPermissionConfig> index = new HashMap<>();
        for (var server : config.servers()) {
            if (namespace.equals(server.namespace())) {
                for (var tool : server.tools()) {
                    var ref = new ToolCatalog.ToolRef(server.name(), tool.name());
                    if (!ref.unambiguous() || index.putIfAbsent(ref.gatewayName(), tool) != null) {
                        throw new IllegalArgumentException("AMBIGUOUS_GATEWAY_NAME");
                    }
                }
            }
        }
        return new Snapshot(config, Map.copyOf(index));
    }

    private void activate(Snapshot snapshot) {
        current.set(snapshot);
        log.info("mercury policy event=loaded version={} publishedAt={} loadedAt={}",
                snapshot.version(), snapshot.config().publishedAt(), Instant.now());
    }

    private void reject(String reason) {
        if (!reason.equals(lastFailure)) {
            log.warn("mercury policy event=rejected reason={} retainedVersion={}", reason, current().version());
            lastFailure = reason;
        }
    }

    record Snapshot(PermissionConfig config, Map<String, ToolPermissionConfig> tools) {
        long version() {
            return config == null ? 0 : config.version();
        }

        boolean allows(McpIdentity identity, String tool) {
            if (identity == null || tool == null) {
                return false;
            }
            var entry = tools.get(tool);
            if (entry == null || !entry.exposure()) {
                return false;
            }
            var permission = entry.permission();
            return permission.applications().contains(identity.application())
                    && (permission.users().contains(identity.userId())
                        || permission.departments().contains(identity.department())
                        || identity.roles().stream().anyMatch(permission.roles()::contains));
        }
    }
}
