package demo.mercury.gateway;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.atomic.AtomicReference;

import demo.mercury.permission.Grant;
import demo.mercury.permission.McpIdentity;
import demo.mercury.permission.PermissionConfig;
import demo.mercury.permission.ToolAsset;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

/** 后台校验整批策略。请求只读快照，不因来源中断或同步阻塞而跳过过期判断。 */
@Component
final class PermissionPolicy {
    private static final Logger log = LoggerFactory.getLogger(PermissionPolicy.class);
    static final Set<String> IDENTITIES = Set.of("research", "customer", "admin");
    private final PermissionProvider provider;
    private final String environment;
    private final String namespace;
    private final String mode;
    private final Clock clock;
    private final Duration maxStale;
    private final long minimumVersion;
    private final AtomicReference<Snapshot> current = new AtomicReference<>(
            new Snapshot(null, Map.of(), null, null, Instant.MIN, null));
    private volatile String lastFailure;
    private volatile long sourceReads;
    private Instant nextPoll = Instant.MIN;
    private int outages;

    @Autowired
    PermissionPolicy(PermissionProvider provider,
            @Value("${spring.ai.alibaba.mcp.nacos.namespace:public}") String namespace,
            @Value("${mercury.mcp.permission.mode:XINGYUN}") String mode,
            @Value("${mercury.mcp.environment:local}") String environment,
            @Value("${mercury.mcp.permission.max-stale-ms:300000}") long maxStaleMs,
            @Value("${mercury.mcp.permission.min-version:1}") long minimumVersion) {
        this(provider, namespace, mode, environment, maxStaleMs, Clock.systemUTC(), minimumVersion);
    }

    PermissionPolicy(PermissionProvider provider, String namespace, String mode) {
        this(provider, namespace, mode, "local", 300000, 1);
    }

    PermissionPolicy(PermissionProvider provider, String namespace, String mode, String environment,
                     long maxStaleMs, Clock clock) {
        this(provider, namespace, mode, environment, maxStaleMs, clock, 1);
    }

    PermissionPolicy(PermissionProvider provider, String namespace, String mode, String environment,
                     long maxStaleMs, Clock clock, long minimumVersion) {
        if (minimumVersion < 1) throw new IllegalArgumentException("INVALID_MINIMUM_VERSION");
        this.minimumVersion = minimumVersion;
        if (maxStaleMs <= 0) throw new IllegalArgumentException("INVALID_STALENESS_LIMIT");
        this.provider = provider;
        this.namespace = namespace;
        this.mode = mode;
        this.environment = environment;
        this.maxStale = Duration.ofMillis(maxStaleMs);
        this.clock = clock;
        if ("XINGYUN".equals(mode)) refresh();
    }

    Snapshot current() {
        return current.get();
    }

    // 目录与策略由不同任务更新，固定同一时点共存的两份不可变数据。
    Access access(ToolCatalog catalog) {
        while (true) {
            var snapshot = current();
            var available = catalog.available();
            var now = clock.instant();
            if (current() == snapshot && catalog.available() == available) return new Access(snapshot, available, now);
        }
    }

    Status status() {
        var state = current();
        var now = clock.instant();
        String failure = lastFailure;
        String result = state.version() == 0 ? (failure == null ? "WAITING" : failure)
                : !state.valid(now) ? "EXPIRED" : failure == null ? "IN_SYNC" : failure;
        return new Status(mode, environment, namespace, state.version(), result, failure,
                state.config() == null ? null : state.config().publishedAt(), state.loadedAt(),
                state.confirmedAt(), state.version() == 0 ? null : state.validUntil(), state.valid(now), sourceReads, minimumVersion, state.validator());
    }

    record Status(String mode, String environment, String namespace, long loadedVersion, String syncResult,
                  String lastFailure, Instant publishedAt, Instant loadedAt, Instant confirmedAt,
                  Instant validUntil, boolean effective, long sourceReads, long minimumVersion, String validator) {}

    @Scheduled(fixedDelayString = "${mercury.mcp.permission.refresh-ms:100}")
    synchronized void poll() {
        if (clock.instant().isBefore(nextPoll)) return;
        refresh();
        if ("ADMIN_UNAVAILABLE".equals(lastFailure) || "SOURCE_UNAVAILABLE".equals(lastFailure)
                || lastFailure != null && lastFailure.startsWith("ADMIN_HTTP_5")) {
            outages = Math.min(outages + 1, 5);
            nextPoll = clock.instant().plusMillis(100L << outages);
        } else {
            outages = 0;
            nextPoll = Instant.MIN;
        }
    }

    synchronized void refresh() {
        try {
            sourceReads++;
            var next = provider.load();
            if (next == null) throw new IllegalArgumentException("EMPTY_POLICY");
            var previous = current();
            var now = clock.instant();
            if (next.version() < minimumVersion) throw new IllegalArgumentException("BELOW_MINIMUM_VERSION");
            if (next.version() < previous.version()) throw new IllegalArgumentException("NON_ADVANCING_VERSION");
            boolean same = next.version() == previous.version();
            if (same && !next.equals(previous.config())) throw new IllegalArgumentException("VERSION_CONTENT_CONFLICT");
            if (next.publishedAt() != null && next.publishedAt().isAfter(now)) {
                throw new IllegalArgumentException("FUTURE_POLICY");
            }
            Instant deadline = now.plus(maxStale);
            if (next.expiresAt() != null && next.expiresAt().isBefore(deadline)) deadline = next.expiresAt();
            if (!now.isBefore(deadline)) throw new IllegalArgumentException("POLICY_EXPIRED");
            // 相同版本只续来源确认时间，不改变首次加载时间和绝对到期时间。
            var index = same ? previous.tools() : compile(next);
            current.set(new Snapshot(next, index, same ? previous.loadedAt() : now, now, deadline, provider.validator()));
            if (!same || lastFailure != null) {
                log.info("mercury policy mode={} event={} version={} publishedAt={} loadedAt={} validUntil={}",
                        mode, same ? "source_recovered" : "loaded", next.version(), next.publishedAt(),
                        current().loadedAt(), deadline);
            }
            lastFailure = null;
        } catch (RuntimeException error) {
            String reason = error.getMessage();
            if (!(error instanceof IllegalArgumentException) || reason == null || !reason.matches("[A-Z0-9_]+")) {
                reason = "INVALID_POLICY";
            }
            if (!reason.equals(lastFailure)) {
                log.warn("mercury policy mode={} event=rejected reason={} retainedVersion={}", mode, reason, current().version());
                lastFailure = reason;
            }
        }
    }

    private Map<String, Entry> compile(PermissionConfig config) {
        Map<ToolAsset, List<Grant>> rules = new HashMap<>();
        for (var grant : config.grants()) {
            rules.computeIfAbsent(grant.asset(), ignored -> new ArrayList<>()).add(grant);
        }
        Map<String, Entry> result = new HashMap<>();
        for (var publication : config.assets()) {
            var key = publication.asset();
            if (!environment.equals(key.environment()) || !namespace.equals(key.namespace())) continue;
            var entry = new Entry(publication, List.copyOf(rules.getOrDefault(key, List.of())));
            if (result.putIfAbsent(key.gatewayName(), entry) != null) {
                throw new IllegalArgumentException("AMBIGUOUS_GATEWAY_NAME");
            }
        }
        return Map.copyOf(result);
    }

    record Entry(PermissionConfig.Publication publication, List<Grant> grants) {}

    record Snapshot(PermissionConfig config, Map<String, Entry> tools, Instant loadedAt, Instant confirmedAt,
                    Instant validUntil, String validator) {
        long version() { return config == null ? 0 : config.version(); }

        boolean valid(Instant at) {
            return config != null && at.isBefore(validUntil)
                    && (config.publishedAt() == null || !at.isBefore(config.publishedAt()));
        }
    }

    enum Decision { ALLOW, DENIED, OFFLINE }

    record Access(Snapshot snapshot, Map<String, ToolAsset> available, Instant at) {
        Decision decide(McpIdentity identity, String name) {
            if (identity == null || name == null || !snapshot.valid(at)) return Decision.DENIED;
            var entry = snapshot.tools().get(name);
            if (entry == null || !entry.publication().exposure()
                    || entry.grants().stream().noneMatch(grant -> grant.matches(identity, at))) return Decision.DENIED;
            return entry.publication().published() && entry.publication().asset().equals(available.get(name))
                    ? Decision.ALLOW : Decision.OFFLINE;
        }

        boolean allows(McpIdentity identity, String name) {
            return decide(identity, name) == Decision.ALLOW;
        }

        long version() { return snapshot.version(); }
    }
}
