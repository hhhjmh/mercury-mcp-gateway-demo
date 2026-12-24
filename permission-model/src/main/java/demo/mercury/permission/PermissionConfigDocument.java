package demo.mercury.permission;

import java.io.IOException;
import java.io.InputStream;
import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.List;
import java.util.Map;
import java.util.Set;

import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.ObjectMapper;

/** ADMIN JSON 与本地 YAML 共享相同的文档结构和校验。 */
public final class PermissionConfigDocument {
    public static final int MAX_BYTES = 1024 * 1024;
    private static final ObjectMapper JSON = new ObjectMapper()
            .enable(JsonParser.Feature.STRICT_DUPLICATE_DETECTION)
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);

    private PermissionConfigDocument() {
    }

    /** Strong validator over the exact published representation, including its version. */
    public static String entityTag(byte[] bytes) {
        try {
            byte[] hash = java.security.MessageDigest.getInstance("SHA-256").digest(bytes);
            return "\"" + java.util.HexFormat.of().formatHex(hash) + "\"";
        } catch (java.security.NoSuchAlgorithmException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    public static PermissionConfig fromJson(InputStream input) throws IOException {
        byte[] bytes = input.readNBytes(MAX_BYTES + 1);
        if (bytes.length > MAX_BYTES) {
            throw new IllegalArgumentException("POLICY_TOO_LARGE");
        }
        Object document;
        try {
            document = JSON.readValue(bytes, Object.class);
        } catch (com.fasterxml.jackson.core.JsonProcessingException exception) {
            throw new IllegalArgumentException("INVALID_JSON");
        }
        return parse(document);
    }

    public static PermissionConfig parse(Object input) {
        var root = map(input);
        if (!(root.get("schemaVersion") instanceof Integer schema) || (schema != 1 && schema != 2)) {
            throw new IllegalArgumentException("UNSUPPORTED_SCHEMA");
        }
        if (schema == 1) {
            optionalFields(root, Set.of("schemaVersion", "version", "servers"), Set.of("publishedAt"));
            var servers = list(root.get("servers")).stream().map(item -> server(map(item))).toList();
            return PermissionConfig.migrate(version(root.get("version")), timestamp(root, "publishedAt"), servers);
        }
        optionalFields(root, Set.of("schemaVersion", "version", "assets", "grants"), Set.of("publishedAt", "expiresAt"));
        return new PermissionConfig(schema, version(root.get("version")), timestamp(root, "publishedAt"),
                timestamp(root, "expiresAt"), list(root.get("assets")).stream().map(item -> publication(map(item))).toList(),
                list(root.get("grants")).stream().map(item -> grant(map(item))).toList());
    }

    private static PermissionConfig.Publication publication(Map<?, ?> entry) {
        fields(entry, Set.of("asset", "published", "exposure"));
        return new PermissionConfig.Publication(asset(map(entry.get("asset"))),
                bool(entry.get("published")), bool(entry.get("exposure")));
    }

    private static ToolAsset asset(Map<?, ?> item) {
        fields(item, Set.of("environment", "namespace", "serverId", "originalToolName"));
        return new ToolAsset(string(item.get("environment")), string(item.get("namespace")),
                string(item.get("serverId")), string(item.get("originalToolName")));
    }

    private static Grant grant(Map<?, ?> entry) {
        optionalFields(entry, Set.of("asset", "application", "subjectType", "subjectId", "enabled"),
                Set.of("validFrom", "validUntil"));
        Grant.SubjectType type;
        try {
            type = Grant.SubjectType.valueOf(string(entry.get("subjectType")));
        } catch (IllegalArgumentException error) {
            throw new IllegalArgumentException("INVALID_SUBJECT_TYPE");
        }
        return new Grant(asset(map(entry.get("asset"))), string(entry.get("application")), type,
                string(entry.get("subjectId")), timestamp(entry, "validFrom"), timestamp(entry, "validUntil"),
                bool(entry.get("enabled")));
    }

    private static boolean bool(Object input) {
        if (input instanceof Boolean value) return value;
        throw new IllegalArgumentException("INVALID_BOOLEAN");
    }

    private static void optionalFields(Map<?, ?> value, Set<String> required, Set<String> optional) {
        if (!value.keySet().containsAll(required)
                || value.keySet().stream().anyMatch(key -> !required.contains(key) && !optional.contains(key))) {
            throw new IllegalArgumentException("INVALID_POLICY_FIELDS");
        }
    }

    private static ServerPermissionConfig server(Map<?, ?> server) {
        fields(server, Set.of("namespace", "name", "tools"));
        return new ServerPermissionConfig(string(server.get("namespace")), string(server.get("name")),
                list(server.get("tools")).stream().map(item -> tool(map(item))).toList());
    }

    private static ToolPermissionConfig tool(Map<?, ?> tool) {
        fields(tool, Set.of("name", "exposure", "permission"));
        if (!(tool.get("exposure") instanceof Boolean exposure)) {
            throw new IllegalArgumentException("INVALID_EXPOSURE");
        }
        var rules = map(tool.get("permission"));
        fields(rules, Set.of("applications", "departments", "roles", "users"));
        return new ToolPermissionConfig(string(tool.get("name")), exposure,
                new ToolPermission(strings(rules.get("applications")), strings(rules.get("departments")),
                        strings(rules.get("roles")), strings(rules.get("users"))));
    }

    private static long version(Object value) {
        if (value instanceof Integer || value instanceof Long) {
            return ((Number) value).longValue();
        }
        throw new IllegalArgumentException("INVALID_VERSION");
    }

    private static Instant timestamp(Map<?, ?> root, String key) {
        try {
            return root.containsKey(key) ? Instant.parse(string(root.get(key))) : null;
        } catch (DateTimeParseException exception) {
            throw new IllegalArgumentException("INVALID_TIMESTAMP");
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
        return list(value).stream().map(PermissionConfigDocument::string).toList();
    }

    private static String string(Object value) {
        if (value instanceof String text) {
            return text;
        }
        throw new IllegalArgumentException("INVALID_STRING");
    }
}
