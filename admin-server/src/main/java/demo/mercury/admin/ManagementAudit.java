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

    private final AuditSubjects subjects;

    ManagementAudit(JdbcClient db, HttpServletRequest request,
            @org.springframework.beans.factory.annotation.Value("${MERCURY_AUDIT_KEY_FILE:}") String file) {
        subjects = new AuditSubjects(file);
        if (subjects.keyId() == null) {
            org.slf4j.LoggerFactory.getLogger(getClass()).warn("Grant audit subject correlation unavailable");
        }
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
                    tool_name,summary,outcome,reason,revision,policy_version,event_kind)
                SELECT ?,?,?,?,?,?,?,?,?,?,draft_revision,published_version,? FROM permission_state WHERE id=1
                """).param(id).param(actor == null ? "anonymous" : actor.id())
                .param(actor == null ? null : actor.department()).param(scope).param(operation)
                .param(server).param(tool).param(summary).param(result).param(reason)
                .param(summary != null && (summary.startsWith("DRAFT") || operation.equals("DRAFT_SAVE"))
                        ? "DRAFT" : "POLICY".equals(summary) ? "REVIEW" : "ACTION").update();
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

    private record Release(AdminActor publisher, String reviewer, long revision, long before, long after,
                           String requestId) {}

    void published(AdminActor actor, long revision, PermissionConfig prior, PermissionConfig next,
                   Map<ToolAsset, AssetStore.Tool> tools) {
        String reviewer = db.sql("""
                SELECT actor FROM policy_review WHERE revision=? AND stage='APPROVED'
                ORDER BY event_id DESC LIMIT 1
                """).param(revision).query(String.class).single();
        var release = new Release(actor, reviewer, revision, prior == null ? 0 : prior.version(), next.version(),
                (String) request.getAttribute("requestId"));
        Map<ToolAsset, PermissionConfig.Publication> old = new HashMap<>(), now = new HashMap<>();
        if (prior != null) prior.assets().forEach(row -> old.put(row.asset(), row));
        next.assets().forEach(row -> now.put(row.asset(), row));
        var keys = new LinkedHashSet<>(old.keySet());
        keys.addAll(now.keySet());
        for (var asset : keys) {
            var off = new PermissionConfig.Publication(asset, false, false);
            var left = old.getOrDefault(asset, off);
            var right = now.getOrDefault(asset, off);
            String dept = tools.get(asset).department();
            if (left.published() != right.published()) {
                delta(release, dept, asset, right.published() ? "LIST" : "DELIST", null);
            }
            if (left.exposure() != right.exposure()) {
                delta(release, dept, asset, right.exposure() ? "EXPOSE" : "HIDE", null);
            }
        }

        var removed = new LinkedHashSet<Grant>();
        if (prior != null) removed.addAll(prior.grants());
        var added = new LinkedHashSet<Grant>();
        for (var grant : next.grants()) if (!removed.remove(grant)) added.add(grant);
        // A subject may have several windows. Match equal windows first, then equal enabled states.
        var remaining = new LinkedHashMap<Subject, List<Grant>>();
        for (var grant : removed) remaining.computeIfAbsent(subject(grant), ignored -> new ArrayList<>()).add(grant);
        for (int pass = 0; pass < 3; pass++) {
            var it = added.iterator();
            while (it.hasNext()) {
                var grant = it.next();
                var candidates = remaining.get(subject(grant));
                if (candidates == null || candidates.isEmpty()) continue;
                var previous = candidates.iterator();
                while (previous.hasNext()) {
                    var oldGrant = previous.next();
                    boolean window = Objects.equals(oldGrant.validFrom(), grant.validFrom())
                            && Objects.equals(oldGrant.validUntil(), grant.validUntil());
                    boolean enabled = oldGrant.enabled() == grant.enabled();
                    if (pass == 0 && !window || pass == 1 && !enabled) continue;
                    String dept = tools.get(grant.asset()).department();
                    if (!enabled) delta(release, dept, grant.asset(),
                            grant.enabled() ? "GRANT_ENABLE" : "GRANT_DISABLE", grant);
                    if (!window) delta(release, dept, grant.asset(), "GRANT_INTERVAL", grant);
                    previous.remove();
                    it.remove();
                    break;
                }
            }
        }
        for (var list : remaining.values()) {
            for (var grant : list) delta(release, tools.get(grant.asset()).department(),
                    grant.asset(), "GRANT_REVOKE", grant);
        }
        for (var grant : added) delta(release, tools.get(grant.asset()).department(),
                grant.asset(), "GRANT_ADD", grant);
    }

    private record Subject(ToolAsset asset, Rule rule) {}
    private Subject subject(Grant grant) { return new Subject(grant.asset(), rule(grant)); }

    private void delta(Release release, String department, ToolAsset asset, String operation, Grant grant) {
        db.sql("""
                INSERT INTO management_audit(event_kind,request_id,actor,department,scope_id,operation,
                    environment,ns,server_id,tool_name,previous_version,policy_version,revision,reviewer,publisher,
                    application,subject_type,subject_ref,key_id,outcome)
                VALUES('RELEASE',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'SUCCESS')
                """).param(release.requestId()).param(release.publisher().id()).param(release.publisher().department())
                .param(department).param(operation).param(asset.environment()).param(asset.namespace())
                .param(asset.serverId()).param(asset.originalToolName()).param(release.before()).param(release.after())
                .param(release.revision()).param(release.reviewer()).param(release.publisher().id())
                .param(grant == null ? null : grant.application()).param(grant == null ? null : grant.subjectType().name())
                .param(grant == null ? null : subjects.subject(grant))
                .param(grant == null ? null : Objects.toString(subjects.keyId(), "UNAVAILABLE")).update();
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
