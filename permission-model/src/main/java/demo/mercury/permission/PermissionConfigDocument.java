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
    private static final int MAX_BYTES = 16 * 1024;
    private static final ObjectMapper JSON = new ObjectMapper()
            .enable(JsonParser.Feature.STRICT_DUPLICATE_DETECTION)
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);

    private PermissionConfigDocument() {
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
        if (!root.keySet().equals(Set.of("schemaVersion", "version", "servers"))
                && !root.keySet().equals(Set.of("schemaVersion", "version", "publishedAt", "servers"))) {
            throw new IllegalArgumentException("INVALID_POLICY_FIELDS");
        }
        if (!(root.get("schemaVersion") instanceof Integer schema)) {
            throw new IllegalArgumentException("UNSUPPORTED_SCHEMA");
        }
        var servers = list(root.get("servers")).stream().map(item -> server(map(item))).toList();
        return new PermissionConfig(schema, version(root.get("version")), timestamp(root), servers);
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
        return list(value).stream().map(PermissionConfigDocument::string).toList();
    }

    private static String string(Object value) {
        if (value instanceof String text) {
            return text;
        }
        throw new IllegalArgumentException("INVALID_STRING");
    }
}
