package demo.mercury.permission;

import java.time.Instant;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/** 两种来源共享的不可变整批策略，发布与可见性独立于授权。 */
public record PermissionConfig(int schemaVersion, long version, Instant publishedAt, Instant expiresAt,
                               List<Publication> assets, List<Grant> grants) {
    public record Publication(ToolAsset asset, boolean published, boolean exposure) {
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

    public PermissionConfig publish(long nextVersion, Instant now) {
        return new PermissionConfig(schemaVersion, nextVersion, now, expiresAt, assets, grants);
    }

    /** v1 的多应用选择器不能表达主体配对，须人工拆分，禁止自动生成笛卡尔积。 */
    public static PermissionConfig migrate(long version, Instant publishedAt, List<ServerPermissionConfig> servers) {
        var assets = new java.util.ArrayList<Publication>();
        var grants = new java.util.ArrayList<Grant>();
        var ids = new HashSet<List<String>>();
        for (var server : servers) {
            if (!ids.add(List.of(server.namespace(), server.name()))) {
                throw new IllegalArgumentException("DUPLICATE_SERVER");
            }
            for (var tool : server.tools()) {
                var key = new ToolAsset("local", server.namespace(), server.name(), tool.name());
                assets.add(new Publication(key, tool.exposure(), tool.exposure()));
                var old = tool.permission();
                if (old.applications().size() > 1) throw new IllegalArgumentException("AMBIGUOUS_LEGACY_APPLICATIONS");
                for (String app : old.applications()) {
                    old.users().forEach(id -> grants.add(new Grant(key, app, Grant.SubjectType.USER, id, null, null, true)));
                    old.departments().forEach(id -> grants.add(new Grant(key, app, Grant.SubjectType.DEPARTMENT, id, null, null, true)));
                    old.roles().forEach(id -> grants.add(new Grant(key, app, Grant.SubjectType.ROLE, id, null, null, true)));
                }
            }
        }
        return new PermissionConfig(2, version, publishedAt, null, assets, grants);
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
