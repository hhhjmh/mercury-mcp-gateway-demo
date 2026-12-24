package demo.mercury.admin;

import java.util.List;
import java.util.Map;
import java.util.function.Function;
import java.util.stream.Collectors;

import com.fasterxml.jackson.databind.JsonNode;
import demo.mercury.permission.ToolAsset;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
class AssetStore {
    private final JdbcClient db;
    private final AssetScope scope;
    private final ManagementAudit audit;

    AssetStore(JdbcClient db, AssetScope scope, ManagementAudit audit) {
        this.audit = audit;
        this.db = db;
        this.scope = scope;
    }

    record ServiceRow(String id, String environment, String namespace, String name, String protocol,
                      String description, String version, String department, String owner, boolean discovered,
                      String syncedAt) {}
    record Tool(ToolAsset asset, String gatewayToolName, String name, String description, String department,
                boolean discovered, String review, String inputSchema, String outputSchema, JsonNode gateway) {}

    private JdbcClient.StatementSpec local(String sql) {
        return db.sql(sql).param(scope.environment()).param(scope.namespace());
    }

    List<ServiceRow> services(AdminActor actor) {
        return local("""
                SELECT * FROM service_asset WHERE environment=? AND ns=? ORDER BY server_id
                """).query((r, n) -> new ServiceRow(r.getString("registry_id"), scope.environment(), scope.namespace(),
                        r.getString("server_id"), r.getString("protocol"), r.getString("description"),
                        r.getString("service_version"), r.getString("department"), r.getString("owner_ref"),
                        r.getBoolean("discovered"), r.getString("synced_at"))).list().stream()
                .filter(row -> actor.sees(row.department())).toList();
    }

    ServiceRow service(AdminActor actor, String name) {
        return services(actor).stream().filter(s -> s.name().equals(name)).findFirst().orElseThrow(AdminActor::denied);
    }

    List<Tool> tools(AdminActor actor, Map<ToolAsset, JsonNode> live) {
        return rows(live).stream().filter(tool -> actor.sees(tool.department())).toList();
    }

    private List<Tool> rows(Map<ToolAsset, JsonNode> live) {
        return local("""
                SELECT t.*,s.department FROM tool_asset t JOIN service_asset s
                ON s.environment=t.environment AND s.ns=t.ns AND s.server_id=t.server_id
                WHERE t.environment=? AND t.ns=? ORDER BY t.server_id,t.tool_name
                """).query((r, n) -> {
                    var key = scope.asset(r.getString("server_id"), r.getString("tool_name"));
                    return new Tool(key, key.gatewayName(), key.originalToolName(), r.getString("description"),
                            r.getString("department"), r.getBoolean("discovered"), r.getString("review_status"),
                            r.getString("input_schema"), r.getString("output_schema"), live.get(key));
                }).list();
    }

    Map<ToolAsset, Tool> allTools() {
        return rows(Map.of()).stream().collect(Collectors.toMap(Tool::asset, Function.identity()));
    }

    Map<ToolAsset, Tool> index(AdminActor actor) {
        return tools(actor, Map.of()).stream().collect(Collectors.toMap(Tool::asset, Function.identity()));
    }

    @Transactional
    public void sync(AdminActor actor, List<DirectoryClient.Server> servers) {
        actor.require(AdminActor.Role.PLATFORM);
        db.sql("SELECT id FROM permission_state WHERE id=1 FOR UPDATE").query(Integer.class).single();
        local("UPDATE service_asset SET discovered=false WHERE environment=? AND ns=?").update();
        local("UPDATE tool_asset SET discovered=false WHERE environment=? AND ns=?").update();
        for (var s : servers) {
            local("""
                    MERGE INTO service_asset(environment,ns,server_id,registry_id,protocol,description,
                    service_version,discovered,synced_at) KEY(environment,ns,server_id)
                    VALUES(?,?,?,?,?,?,?,true,CURRENT_TIMESTAMP)
                    """).param(s.name()).param(s.id()).param(s.protocol()).param(s.description()).param(s.version()).update();
            for (var t : s.tools()) {
                local("""
                        MERGE INTO tool_asset(environment,ns,server_id,tool_name,description,input_schema,
                        output_schema,discovered) KEY(environment,ns,server_id,tool_name)
                        VALUES(?,?,?,?,?,?,?,true)
                        """).param(s.name()).param(t.asset().originalToolName()).param(t.description())
                        .param(t.inputSchema()).param(t.outputSchema()).update();
            }
        }
        audit.record(actor, "*", "SYNC", null, null, "services=" + servers.size());
    }

    java.time.Instant since(AdminActor actor, String server) {
        service(actor, server);
        return local("SELECT owned_since FROM service_asset WHERE environment=? AND ns=? AND server_id=? AND department=?")
                .param(server).param(actor.department()).query(java.time.OffsetDateTime.class)
                .optional().orElseThrow(AdminActor::denied).toInstant();
    }

    void assign(String server, String department, String owner) {
        if (department == null || !List.of("research", "customer").contains(department)
                || owner == null || !owner.matches("[a-zA-Z0-9_.-]{1,80}")) throw new IllegalArgumentException();
        db.sql("UPDATE service_asset SET owned_since=CASE WHEN department=? THEN owned_since ELSE CURRENT_TIMESTAMP END, department=?, owner_ref=? WHERE environment=? AND ns=? AND server_id=?")
                .param(department).param(department).param(owner).param(scope.environment()).param(scope.namespace()).param(server).update();
    }

    void reset(String server) {
        local("UPDATE tool_asset SET review_status='PENDING' WHERE environment=? AND ns=? AND server_id=?")
                .param(server).update();
    }

    void review(ToolAsset key, String stage) {
        db.sql("""
                UPDATE tool_asset SET review_status=? WHERE environment=? AND ns=? AND server_id=? AND tool_name=?
                """).param(stage).param(key.environment()).param(key.namespace()).param(key.serverId())
                .param(key.originalToolName()).update();
    }

    void freeze(long version) {
        db.sql("""
                INSERT INTO version_owner(policy_version,server_id,department)
                SELECT ?,server_id,department FROM service_asset WHERE environment=? AND ns=? AND department IS NOT NULL
                """).param(version).param(scope.environment()).param(scope.namespace()).update();
    }

    List<String> owners(long version, String department) {
        return db.sql("SELECT server_id FROM version_owner WHERE policy_version=? AND department=?")
                .param(version).param(department).query(String.class).list();
    }
}
