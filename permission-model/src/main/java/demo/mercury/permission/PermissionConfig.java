package demo.mercury.permission;

import java.time.Instant;
import java.util.HashSet;
import java.util.List;

/** 两种来源共享的不可变整批策略，上架状态独立于授权。 */
public record PermissionConfig(int schemaVersion, long version, Instant publishedAt, Instant expiresAt,
                               List<Publication> assets, List<Grant> grants) {
    public record Publication(ToolAsset asset, boolean published) {
        public Publication {
            if (asset == null) throw new IllegalArgumentException("MISSING_ASSET");
        }
    }

    public PermissionConfig {
        if (schemaVersion != 2) throw new IllegalArgumentException("UNSUPPORTED_SCHEMA");
        if (version <= 0) throw new IllegalArgumentException("INVALID_VERSION");
        if (publishedAt != null && expiresAt != null && !publishedAt.isBefore(expiresAt)) {
            throw new IllegalArgumentException("INVALID_POLICY_INTERVAL");
        }
        assets = List.copyOf(assets);
        grants = List.copyOf(grants);
        var ids = new HashSet<ToolAsset>();
        for (var entry : assets) {
            if (!ids.add(entry.asset())) throw new IllegalArgumentException("DUPLICATE_ASSET");
        }
        var unique = new HashSet<Grant>();
        for (var rule : grants) {
            if (!ids.contains(rule.asset())) throw new IllegalArgumentException("UNKNOWN_ASSET");
            if (!unique.add(rule)) throw new IllegalArgumentException("DUPLICATE_GRANT");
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
}
