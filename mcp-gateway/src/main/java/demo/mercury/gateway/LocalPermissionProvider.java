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
import demo.mercury.permission.ServerPermissionConfig;
import demo.mercury.permission.ToolPermission;
import demo.mercury.permission.ToolPermissionConfig;
import org.springframework.core.io.ClassPathResource;
import org.yaml.snakeyaml.LoaderOptions;
import org.yaml.snakeyaml.Yaml;
import org.yaml.snakeyaml.constructor.SafeConstructor;
import org.yaml.snakeyaml.error.YAMLException;

/** 将严格校验的 YAML 映射为共享模型，旧格式仅在读入时转换。 */
final class LocalPermissionProvider implements PermissionProvider {
    private static final int MAX_BYTES = 16 * 1024;
    private final Path file;
    private final String namespace;
    private final PermissionConfig bundled;

    LocalPermissionProvider(String externalFile, String namespace) {
        file = externalFile.isBlank() ? null : Path.of(externalFile).toAbsolutePath();
        this.namespace = namespace;
        bundled = file == null ? read() : null;
    }

    @Override
    public PermissionConfig load() {
        return bundled == null ? read() : bundled;
    }

    private PermissionConfig read() {
        try (InputStream input = file == null ? new ClassPathResource("mercury-permissions.yml").getInputStream()
                : Files.newInputStream(file)) {
            byte[] bytes = input.readNBytes(MAX_BYTES + 1);
            if (bytes.length > MAX_BYTES) {
                throw new IllegalArgumentException("POLICY_TOO_LARGE");
            }
            var options = new LoaderOptions();
            options.setAllowDuplicateKeys(false);
            options.setMaxAliasesForCollections(0);
            var root = map(new Yaml(new SafeConstructor(options)).load(new java.io.ByteArrayInputStream(bytes)));
            return root.containsKey("schemaVersion") ? PermissionConfigDocument.parse(root) : migrate(root);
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
        var names = mapping.stream().flatMap(server -> server.tools().stream())
                .map(ToolPermissionConfig::name).toList();
        if (names.stream().distinct().count() != names.size()) {
            throw new IllegalArgumentException("AMBIGUOUS_LEGACY_TOOL");
        }
        var app = legacyTools(root.get("applicationGrants"), names);
        var users = PermissionPolicy.IDENTITIES.stream().collect(java.util.stream.Collectors.toMap(
                identity -> identity, identity -> legacyTools(grants.get(identity), names)));
        var servers = mapping.stream().map(server -> {
            var tools = server.tools().stream().map(ref -> {
                var allowed = users.keySet().stream().filter(user -> users.get(user).contains(ref.name())).toList();
                var rule = new ToolPermission(app.contains(ref.name()) ? List.of("mercury-demo") : List.of(),
                        List.of(), List.of(), allowed);
                return new ToolPermissionConfig(ref.name(), true, rule);
            }).toList();
            return new ServerPermissionConfig(namespace, server.name(), tools);
        }).toList();
        return new PermissionConfig(1, version(root.get("version")), timestamp(root), servers);
    }

    private List<ServerPermissionConfig> legacyMapping() {
        try (var input = new ClassPathResource("mercury-permissions.yml").getInputStream()) {
            var root = map(new Yaml(new SafeConstructor(new LoaderOptions())).load(input));
            return PermissionConfigDocument.parse(root).servers();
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
