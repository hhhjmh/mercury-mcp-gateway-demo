package demo.mercury.gateway;

import java.io.IOException;
import java.io.InputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.List;
import java.util.Map;
import java.util.Set;

import demo.mercury.permission.PermissionConfig;
import demo.mercury.permission.PermissionConfigDocument;
import demo.mercury.permission.Grant;
import demo.mercury.permission.ToolAsset;
import org.springframework.core.io.ClassPathResource;
import org.yaml.snakeyaml.DumperOptions;
import org.yaml.snakeyaml.LoaderOptions;
import org.yaml.snakeyaml.representer.Representer;
import org.yaml.snakeyaml.Yaml;
import org.yaml.snakeyaml.constructor.SafeConstructor;
import org.yaml.snakeyaml.error.YAMLException;

/** 将严格校验的 YAML 映射为共享模型，旧格式仅在读入时转换。 */
final class LocalPermissionProvider implements PermissionProvider {
    private static final int MAX_BYTES = PermissionConfigDocument.MAX_BYTES;
    private final Path file;
    private final String namespace;
    private PermissionConfig cached;
    private byte[] lastBytes;

    LocalPermissionProvider(String externalFile, String namespace) {
        file = externalFile.isBlank() ? null : Path.of(externalFile).toAbsolutePath();
        this.namespace = namespace;
    }

    private void sample(int status, int size, long start, long read, long compared) {
        if (Boolean.getBoolean("mercury.measure")) {
            org.slf4j.LoggerFactory.getLogger(getClass()).info(
                    "source timing code={} bytes={} read={} compare={} parse={} epoch={}",
                    status, size, (read - start) / 1000, (compared - read) / 1000,
                    (System.nanoTime() - compared) / 1000, System.currentTimeMillis());
        }
    }

    @Override
    public synchronized PermissionConfig load() {
        long start = System.nanoTime();
        if (file == null && cached != null) return cached;
        try (InputStream input = file == null ? new ClassPathResource("mercury-permissions.yml").getInputStream()
                : Files.newInputStream(file)) {
            byte[] bytes = input.readNBytes(MAX_BYTES + 1);
            if (bytes.length > MAX_BYTES) {
                throw new IllegalArgumentException("POLICY_TOO_LARGE");
            }
            // Timestamp and size alone cannot confirm source health or same-size replacements.
            long read = System.nanoTime();
            boolean same = java.util.Arrays.equals(bytes, lastBytes);
            long compared = System.nanoTime();
            if (same) {
                sample(304, bytes.length, start, read, compared);
                return cached;
            }
            var options = new LoaderOptions();
            options.setAllowDuplicateKeys(false);
            options.setMaxAliasesForCollections(0);
            var output = new DumperOptions();
            var yaml = new Yaml(new SafeConstructor(options), new Representer(output), output, options);
            var root = map(yaml.load(new java.io.ByteArrayInputStream(bytes)));
            cached = root.containsKey("schemaVersion") ? PermissionConfigDocument.parse(root) : migrate(root);
            lastBytes = bytes;
            sample(200, bytes.length, start, read, compared);
            return cached;
        } catch (IOException exception) {
            throw new IllegalArgumentException("SOURCE_UNAVAILABLE");
        } catch (YAMLException exception) {
            throw new IllegalArgumentException("INVALID_YAML");
        }
    }

    private PermissionConfig migrate(Map<?, ?> root) {
        fields(root, Set.of("version", "publishedAt", "applicationGrants", "grants"));
        var grants = map(root.get("grants"));
        fields(grants, PermissionPolicy.IDENTITIES);
        // 旧版短名只绑定随包示例配置，禁止把历史授权扩散到后来发现的同名工具。
        var mapping = legacyMapping();
        var names = mapping.stream().map(asset -> asset.originalToolName()).toList();
        if (names.stream().distinct().count() != names.size()) {
            throw new IllegalArgumentException("AMBIGUOUS_LEGACY_TOOL");
        }
        var app = legacyTools(root.get("applicationGrants"), names);
        var users = new java.util.TreeMap<String, List<String>>();
        PermissionPolicy.IDENTITIES.forEach(id -> users.put(id, legacyTools(grants.get(id), names)));
        var grantsV2 = new java.util.ArrayList<Grant>();
        for (var asset : mapping) {
            if (!app.contains(asset.originalToolName())) continue;
            users.forEach((user, tools) -> {
                if (tools.contains(asset.originalToolName())) {
                    grantsV2.add(new Grant(asset, "mercury-demo",
                            Grant.SubjectType.USER, user, null, null, true));
                }
            });
        }
        return new PermissionConfig(2, version(root.get("version")), timestamp(root), null,
                mapping.stream().map(asset -> new PermissionConfig.Publication(asset, true, true)).toList(), grantsV2);
    }

    private List<ToolAsset> legacyMapping() {
        try (var input = new ClassPathResource("mercury-permissions.yml").getInputStream()) {
            var root = map(new Yaml(new SafeConstructor(new LoaderOptions())).load(input));
            return PermissionConfigDocument.parse(root).assets().stream().map(entry ->
                    new ToolAsset("local", namespace, entry.asset().serverId(),
                            entry.asset().originalToolName())).toList();
        } catch (IOException e) {
            throw new IllegalArgumentException("SOURCE_UNAVAILABLE");
        }
    }

    private List<String> legacyTools(Object input, List<String> known) {
        var names = strings(input);
        if (names.stream().distinct().count() != names.size() || !known.containsAll(names)) {
            throw new IllegalArgumentException("INVALID_LEGACY_TOOL");
        }
        return names;
    }

    private static long version(Object value) {
        if (value instanceof Integer || value instanceof Long) {
            return ((Number) value).longValue();
        }
        throw new IllegalArgumentException("INVALID_VERSION");
    }

    private static Instant timestamp(Map<?, ?> root) {
        try {
            return root.containsKey("publishedAt") ? Instant.parse(string(root.get("publishedAt"))) : null;
        } catch (DateTimeParseException exception) {
            throw new IllegalArgumentException("INVALID_PUBLISHED_AT");
        }
    }

    private static void fields(Map<?, ?> value, Set<String> keys) {
        if (!value.keySet().equals(keys)) {
            throw new IllegalArgumentException("INVALID_POLICY_FIELDS");
        }
    }

    private static Map<?, ?> map(Object value) {
        if (value instanceof Map<?, ?> mapping) {
            return mapping;
        }
        throw new IllegalArgumentException("INVALID_MAPPING");
    }

    private static List<?> list(Object value) {
        if (value instanceof List<?> entries) {
            return entries;
        }
        throw new IllegalArgumentException("INVALID_LIST");
    }

    private static List<String> strings(Object value) {
        return list(value).stream().map(LocalPermissionProvider::string).toList();
    }

    private static String string(Object value) {
        if (value instanceof String text) {
            return text;
        }
        throw new IllegalArgumentException("INVALID_STRING");
    }
}
