package demo.mercury.admin;

import com.fasterxml.jackson.databind.JsonNode;
import demo.mercury.permission.AuditQuery;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/api/admin/audits")
class AuditRoutes {
    private final ManagementAudit audit;
    private final DirectoryClient gateway;
    private final AssetScope scope;
    private final AssetStore assets;

    AuditRoutes(ManagementAudit audit, DirectoryClient gateway, AssetScope scope, AssetStore assets) {
        this.audit = audit;
        this.gateway = gateway;
        this.scope = scope;
        this.assets = assets;
    }

    @GetMapping("/status")
    JsonNode status() { return gateway.journal(); }

    @PostMapping("/management")
    AuditQuery.Page management(@RequestAttribute AdminActor actor, @RequestBody AuditQuery query) {
        return audit.query(actor, query);
    }

    @PostMapping("/calls")
    JsonNode calls(@RequestAttribute AdminActor actor, @RequestBody AuditQuery query) {
        var since = actor.platform() ? null : assets.since(actor, query.server());
        return gateway.audit(new AuditQuery.Calls(query, scope.environment(), scope.namespace(), since));
    }
}
