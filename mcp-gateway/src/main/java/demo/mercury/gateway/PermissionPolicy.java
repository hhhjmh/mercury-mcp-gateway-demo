package demo.mercury.gateway;

import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.atomic.AtomicReference;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.io.ClassPathResource;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.yaml.snakeyaml.LoaderOptions;
import org.yaml.snakeyaml.Yaml;
import org.yaml.snakeyaml.constructor.SafeConstructor;
import org.yaml.snakeyaml.error.YAMLException;

/** 加载单应用策略快照，校验完成后一次替换，失败时保留最近一次有效版本。 */
@Component
final class PermissionPolicy {
    private static final Logger log = LoggerFactory.getLogger(PermissionPolicy.class);
    private static final int MAX_BYTES = 16 * 1024;
    static final Set<String> IDENTITIES = Set.of("research", "customer", "admin");
    private static final Set<String> FIELDS = Set.of("version", "publishedAt", "applicationGrants", "grants");
    private final Path file;
    private final AtomicReference<Snapshot> current = new AtomicReference<>();
    private String lastFailure;

    PermissionPolicy(@Value("${mercury.permissions.file:}") String externalFile) {
        file = externalFile.isBlank() ? null : Path.of(externalFile).toAbsolutePath();
        try {
            activate(read());
        } catch (IOException | IllegalArgumentException exception) {
            throw new IllegalStateException("初始 Mercury 权限策略加载失败", exception);
        }
    }

    Snapshot current() {
        return current.get();
    }

    @Scheduled(fixedDelay = 100)
    void refresh() {
        if (file == null) {
            return;
        }
        try {
            Snapshot candidate = read();
            Snapshot previous = current();
            if (candidate.version() > previous.version()) {
                activate(candidate);
            } else if (!candidate.equals(previous)) {
                throw new IllegalArgumentException("NON_ADVANCING_VERSION");
            } else if (lastFailure != null) {
                log.info("mercury policy event=source_recovered version={}", previous.version());
            }
            lastFailure = null;
        } catch (IOException exception) {
            reject("SOURCE_UNAVAILABLE");
        } catch (IllegalArgumentException exception) {
            reject(exception.getMessage());
        }
    }

    private void activate(Snapshot snapshot) {
        current.set(snapshot);
        log.info("mercury policy event=loaded version={} publishedAt={} loadedAt={}",
                snapshot.version(), snapshot.publishedAt(), Instant.now());
    }

    private void reject(String reason) {
        if (!reason.equals(lastFailure)) {
            log.warn("mercury policy event=rejected reason={} retainedVersion={}", reason, current().version());
            lastFailure = reason;
        }
    }

    private Snapshot read() throws IOException {
        try (InputStream input = file == null ? new ClassPathResource("mercury-permissions.yml").getInputStream()
                : Files.newInputStream(file)) {
            byte[] content = input.readNBytes(MAX_BYTES + 1);
            if (content.length > MAX_BYTES) {
                throw new IllegalArgumentException("POLICY_TOO_LARGE");
            }
            var options = new LoaderOptions();
            options.setAllowDuplicateKeys(false);
            options.setMaxAliasesForCollections(0);
            var yaml = new Yaml(new SafeConstructor(options));
            return parse(yaml.load(new String(content, StandardCharsets.UTF_8)));
        } catch (YAMLException exception) {
            throw new IllegalArgumentException("INVALID_YAML");
        }
    }

    private Snapshot parse(Object input) {
        if (!(input instanceof Map<?, ?> document) || !document.keySet().equals(FIELDS)) {
            throw new IllegalArgumentException("INVALID_POLICY_FIELDS");
        }
        Object version = document.get("version");
        if (!(version instanceof Integer || version instanceof Long) || ((Number) version).longValue() <= 0) {
            throw new IllegalArgumentException("INVALID_VERSION");
        }
        Instant publishedAt;
        try {
            if (!(document.get("publishedAt") instanceof String timestamp)) {
                throw new IllegalArgumentException("INVALID_PUBLISHED_AT");
            }
            publishedAt = Instant.parse(timestamp);
        } catch (DateTimeParseException exception) {
            throw new IllegalArgumentException("INVALID_PUBLISHED_AT");
        }
        Set<String> appGrants = toolGrants(document.get("applicationGrants"));
        if (!(document.get("grants") instanceof Map<?, ?> grants) || !grants.keySet().equals(IDENTITIES)) {
            throw new IllegalArgumentException("INVALID_IDENTITIES");
        }
        Map<String, Set<String>> userGrants = new HashMap<>();
        for (String identity : IDENTITIES) {
            userGrants.put(identity, toolGrants(grants.get(identity)));
        }
        return new Snapshot(((Number) version).longValue(), publishedAt, appGrants, Map.copyOf(userGrants));
    }

    private Set<String> toolGrants(Object input) {
        if (!(input instanceof List<?> names)) {
            throw new IllegalArgumentException("INVALID_GRANTS");
        }
        Set<String> tools = new HashSet<>();
        for (Object name : names) {
            var tool = ToolCatalog.TOOLS.stream().filter(ref -> ref.name().equals(name)).findFirst()
                    .orElseThrow(() -> new IllegalArgumentException("UNKNOWN_TOOL"));
            if (!tools.add(tool.gatewayName())) {
                throw new IllegalArgumentException("DUPLICATE_TOOL");
            }
        }
        return Set.copyOf(tools);
    }

    record Snapshot(long version, Instant publishedAt, Set<String> applicationGrants,
                    Map<String, Set<String>> grants) {
        boolean allows(Object identity, String tool) {
            return tool != null && applicationGrants.contains(tool)
                    && identity instanceof String name && grants.getOrDefault(name, Set.of()).contains(tool);
        }
    }
}
