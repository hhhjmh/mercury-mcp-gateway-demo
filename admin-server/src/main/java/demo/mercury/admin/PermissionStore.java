package demo.mercury.admin;

import java.time.Instant;
import java.time.OffsetDateTime;
import java.util.List;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import demo.mercury.permission.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import static org.springframework.http.HttpStatus.CONFLICT;

@Service
class PermissionStore {
    private final JdbcTemplate db;
    private final AssetScope scope;
    private final ObjectMapper json;
    private static final String VERSION = "SELECT version FROM mcp_policy_state WHERE env=? AND ns=?";
    private static final String TOOLS = """
            FROM mcp_service s JOIN mcp_tool t ON s.id=t.service_id
            WHERE s.env=? AND s.ns=?
            """;

    PermissionStore(JdbcTemplate db, AssetScope scope, ObjectMapper json) {
        this.db = db;
        this.scope = scope;
        this.json = json;
    }

    @jakarta.annotation.PostConstruct
    void initialize() {
        db.update("""
            INSERT INTO mcp_policy_state(env,ns,version)
            SELECT ?,?,1 WHERE NOT EXISTS (SELECT 1 FROM mcp_policy_state WHERE env=? AND ns=?)
            """, scope.environment(), scope.namespace(), scope.environment(), scope.namespace());
    }

    private long version(boolean lock) {
        return db.queryForObject(VERSION + (lock ? " FOR UPDATE" : ""), Long.class, scope.environment(), scope.namespace());
    }

    private void check(long expected) {
        if (version(true) != expected) throw new ResponseStatusException(CONFLICT, "STALE_VERSION");
    }

    private void record(String operation, String target) {
        db.update("INSERT INTO mcp_admin_log(env,ns,operation,target,policy_version) VALUES(?,?,?,?,?)",
                scope.environment(), scope.namespace(), operation, target, version(false));
    }

    // 仅合并技术定义。空目录或短时离线不能改变业务开关。
    @Transactional
    public void sync(JsonNode directory) {
        version(true);
        int added = 0;
        for (var item : directory) {
            var key = json.convertValue(item.required("asset"), ToolAsset.class);
            scope.check(key);
            db.update("MERGE INTO mcp_service(env,ns,name) KEY(env,ns,name) VALUES(?,?,?)",
                    key.environment(), key.namespace(), key.serverId());
            long service = db.queryForObject("SELECT id FROM mcp_service WHERE env=? AND ns=? AND name=?",
                    Long.class, key.environment(), key.namespace(), key.serverId());
            String input = item.path("inputSchema").toString();
            String output = item.path("outputSchema").toString();
            String description = item.path("description").asText("");
            int updated = db.update("""
                    UPDATE mcp_tool SET description=?,input_schema=?,output_schema=? WHERE service_id=? AND name=?
                    """, description, input, output, service, key.originalToolName());
            if (updated == 0) {
                db.update("INSERT INTO mcp_tool(service_id,name,description,input_schema,output_schema) VALUES(?,?,?,?,?)",
                        service, key.originalToolName(), description, input, output);
                added++;
            }
        }
        if (added > 0) advance();
        record("SYNC", "new=" + added);
    }

    record Tool(ToolAsset asset, String description, String inputSchema, String outputSchema) {}
    record View(PermissionConfig policy, List<Tool> tools) {}

    @Transactional
    public View view() {
        var policy = current();
        var tools = db.query("SELECT s.name,t.name,t.description,t.input_schema,t.output_schema " + TOOLS + " ORDER BY t.id",
                (rs,i) -> new Tool(scope.asset(rs.getString(1), rs.getString(2)), rs.getString(3),
                        rs.getString(4), rs.getString(5)), scope.environment(), scope.namespace());
        return new View(policy, tools);
    }

    @Transactional
    public PermissionConfig current() {
        long revision = version(true);
        var assets = db.query("SELECT s.name,t.name,t.published " + TOOLS + " ORDER BY t.id",
                (rs,i) -> new PermissionConfig.Publication(scope.asset(rs.getString(1), rs.getString(2)), rs.getBoolean(3)),
                scope.environment(), scope.namespace());
        var grants = db.query("""
                SELECT s.name,t.name,g.application,g.subject_type,g.subject_id,g.valid_from,g.valid_until,g.enabled
                FROM mcp_service s JOIN mcp_tool t ON s.id=t.service_id JOIN mcp_grant g ON t.id=g.tool_id
                WHERE s.env=? AND s.ns=? ORDER BY g.id
                """, (rs,i) -> new Grant(scope.asset(rs.getString(1), rs.getString(2)), rs.getString(3),
                Grant.SubjectType.valueOf(rs.getString(4)), rs.getString(5),
                instant(rs.getObject(6, OffsetDateTime.class)), instant(rs.getObject(7, OffsetDateTime.class)),
                rs.getBoolean(8)), scope.environment(), scope.namespace());
        return new PermissionConfig(2, revision, null, null, assets, grants);
    }

    private static Instant instant(OffsetDateTime time) { return time == null ? null : time.toInstant(); }

    private long toolId(ToolAsset asset) {
        scope.check(asset);
        var ids = db.queryForList("SELECT t.id " + TOOLS + " AND s.name=? AND t.name=?", Long.class,
                asset.environment(), asset.namespace(), asset.serverId(), asset.originalToolName());
        if (ids.size() != 1) throw new IllegalArgumentException("UNKNOWN_TOOL");
        return ids.get(0);
    }

    @Transactional
    public void publish(long expected, ToolAsset asset, boolean published) {
        check(expected);
        db.update("UPDATE mcp_tool SET published=? WHERE id=?", published, toolId(asset));
        advance();
        record(published ? "ENABLE" : "DISABLE", asset.gatewayName());
    }

    @Transactional
    public void authorize(long expected, Grant grant, boolean revoke) {
        check(expected);
        if (grant == null) throw new IllegalArgumentException();
        long tool = toolId(grant.asset());
        int removed = db.update("""
                DELETE FROM mcp_grant WHERE tool_id=? AND application=? AND subject_type=? AND subject_id=?
                """, tool, grant.application(), grant.subjectType().name(), grant.subjectId());
        if (!revoke) {
            db.update("""
                    INSERT INTO mcp_grant(tool_id,application,subject_type,subject_id,valid_from,valid_until,enabled)
                    VALUES(?,?,?,?,?,?,?)
                    """, tool, grant.application(), grant.subjectType().name(), grant.subjectId(),
                    grant.validFrom(), grant.validUntil(), grant.enabled());
        } else if (removed == 0) throw new IllegalArgumentException("UNKNOWN_GRANT");
        advance();
        record(revoke ? "REVOKE" : "SAVE_GRANT", grant.asset().gatewayName() + " " + grant.application()
                + " " + grant.subjectType() + " " + grant.subjectId());
    }

    byte[] encode(PermissionConfig config) {
        try {
            byte[] bytes = json.writeValueAsBytes(config);
            if (bytes.length > PermissionConfigDocument.MAX_BYTES) throw new IllegalArgumentException("POLICY_TOO_LARGE");
            return bytes;
        } catch (java.io.IOException e) {
            throw new IllegalStateException("Cannot encode policy");
        }
    }

    private void advance() {
        db.update("UPDATE mcp_policy_state SET version=version+1 WHERE env=? AND ns=?", scope.environment(), scope.namespace());
        encode(current()); // 超限回滚整笔事务，避免产生 Gateway 无法加载的策略。
    }
}
