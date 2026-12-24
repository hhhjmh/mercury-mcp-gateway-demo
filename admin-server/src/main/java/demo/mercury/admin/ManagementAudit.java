package demo.mercury.admin;

import java.util.*;
import java.time.OffsetDateTime;
import demo.mercury.permission.*;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Service;

@Service
class ManagementAudit {
    private final JdbcClient db;
    private final HttpServletRequest request;

    ManagementAudit(JdbcClient db, HttpServletRequest request) {
        this.db = db;
        this.request = request;
    }

    void record(AdminActor actor, String scope, String op, String server, String tool, String summary) {
        insert((String) request.getAttribute("requestId"), actor, scope, op, server, tool, summary, "SUCCESS", null);
    }

    private void insert(String id, AdminActor actor, String scope, String operation, String server, String tool,
                        String summary, String result, String reason) {
        db.sql("""
                INSERT INTO management_audit(request_id,actor,department,scope_id,operation,server_id,
                    tool_name,summary,outcome,reason,revision,policy_version)
                SELECT ?,?,?,?,?,?,?,?,?,?,draft_revision,published_version FROM permission_state WHERE id=1
                """).param(id).param(actor == null ? "anonymous" : actor.id())
                .param(actor == null ? null : actor.department()).param(scope).param(operation)
                .param(server).param(tool).param(summary).param(result).param(reason).update();
    }

    void failure(HttpServletRequest http, int status) {
        var actor = (AdminActor) http.getAttribute("actor");
        Object handler = http.getAttribute(org.springframework.web.servlet.HandlerMapping.BEST_MATCHING_HANDLER_ATTRIBUTE);
        String op = handler instanceof org.springframework.web.method.HandlerMethod method
                ? method.getMethod().getName().toUpperCase(Locale.ROOT) : "AUTHENTICATE";
        try {
            insert((String) http.getAttribute("requestId"), actor, actor == null ? "*" : actor.department(),
                    op, null, null, null, status == 401 || status == 403 ? "DENIED" : "FAILED", "HTTP_" + status);
        } catch (RuntimeException unavailable) {
            org.slf4j.LoggerFactory.getLogger(getClass()).warn("Management failure audit unavailable");
        }
    }

    private record Rule(String application, Grant.SubjectType type, String id) {}

    private static Map<ToolAsset, List<Grant>> byTool(PermissionConfig config) {
        return config.grants().stream().collect(java.util.stream.Collectors.groupingBy(Grant::asset));
    }

    void changes(AdminActor actor, PermissionConfig before, PermissionConfig after, Map<ToolAsset, AssetStore.Tool> tools) {
        var old = new HashMap<ToolAsset, PermissionConfig.Publication>();
        var next = new HashMap<ToolAsset, PermissionConfig.Publication>();
        before.assets().forEach(p -> old.put(p.asset(), p));
        after.assets().forEach(p -> next.put(p.asset(), p));
        var prior = byTool(before);
        var current = byTool(after);
        var keys = new HashSet<>(old.keySet());
        keys.addAll(next.keySet());
        for (var key : keys) {
            var off = new PermissionConfig.Publication(key, false, false);
            var left = old.getOrDefault(key, off);
            var right = next.getOrDefault(key, off);
            var dept = tools.get(key).department();
            String server = key.serverId(), name = key.originalToolName();
            if (left.published() != right.published()) {
                record(actor, dept, right.published() ? "LIST" : "DELIST", server, name, "DRAFT");
            }
            if (left.exposure() != right.exposure()) {
                record(actor, dept, right.exposure() ? "EXPOSE" : "HIDE", server, name, "DRAFT");
            }
            var removed = new HashSet<>(prior.getOrDefault(key, List.of()));
            var added = new HashSet<>(current.getOrDefault(key, List.of()));
            removed.removeAll(current.getOrDefault(key, List.of()));
            added.removeAll(prior.getOrDefault(key, List.of()));
            var counts = new HashMap<Rule, Integer>();
            for (var grant : removed) counts.merge(rule(grant), 1, Integer::sum);
            int changed = 0;
            for (var grant : added) {
                if (counts.getOrDefault(rule(grant), 0) > 0) {
                    counts.merge(rule(grant), -1, Integer::sum);
                    changed++;
                }
            }
            if (changed > 0) record(actor, dept, "GRANT_EDIT", server, name, "DRAFT count=" + changed);
            if (removed.size() > changed) record(actor, dept, "GRANT_REVOKE", server, name, "DRAFT count=" + (removed.size()-changed));
            if (added.size() > changed) record(actor, dept, "GRANT_ADD", server, name, "DRAFT count=" + (added.size()-changed));
        }
    }

    private Rule rule(Grant grant) {
        return new Rule(grant.application(), grant.subjectType(), grant.subjectId());
    }

    AuditQuery.Page query(AdminActor actor, AuditQuery filter) {
        var values = new ArrayList<Object>();
        String sql = "SELECT * FROM management_audit WHERE 1=1";
        if (!actor.platform()) {
            sql += " AND scope_id=?";
            values.add(actor.department());
        }
        sql += filter.clause(values, false);
        return filter.result(db.sql(sql).params(values).query((rs, index) -> {
            var row = new LinkedHashMap<String, Object>();
            var meta = rs.getMetaData();
            for (int i = 1; i <= meta.getColumnCount(); i++) {
                Object value = rs.getObject(i);
                if (value instanceof OffsetDateTime time) value = time.toInstant().toString();
                row.put(meta.getColumnName(i).toLowerCase(Locale.ROOT), value);
            }
            return row;
        }).list());
    }
}
