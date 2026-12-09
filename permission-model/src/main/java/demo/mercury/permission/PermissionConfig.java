package demo.mercury.permission;

import java.time.Instant;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

public record PermissionConfig(int schemaVersion, long version, Instant publishedAt,
                               List<ServerPermissionConfig> servers) {
    public PermissionConfig {
        if (schemaVersion != 1) {
            throw new IllegalArgumentException("UNSUPPORTED_SCHEMA");
        }
        if (version <= 0) {
            throw new IllegalArgumentException("INVALID_VERSION");
        }
        servers = List.copyOf(servers);
        var ids = new HashSet<List<String>>();
        for (var server : servers) {
            if (!ids.add(List.of(server.namespace(), server.name()))) {
                throw new IllegalArgumentException("DUPLICATE_SERVER");
            }
        }
    }

    static void name(String name) {
        if (name == null || !name.matches("[A-Za-z0-9_.-]+")) {
            throw new IllegalArgumentException("INVALID_NAME");
        }
    }

    static void toolComponent(String name) {
        name(name);
        if (name.contains("_tools_")) {
            throw new IllegalArgumentException("AMBIGUOUS_GATEWAY_NAME");
        }
    }

    static Set<String> selectors(List<String> values) {
        var unique = new HashSet<String>();
        for (String value : values) {
            name(value);
            if (!unique.add(value)) {
                throw new IllegalArgumentException("DUPLICATE_SELECTOR");
            }
        }
        return Set.copyOf(unique);
    }
}
