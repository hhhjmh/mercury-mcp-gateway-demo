package demo.mercury.admin;

import java.util.List;
import java.util.Map;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

@RestController
@RequestMapping("/api/admin")
class CatalogRoutes {
    private final DirectoryClient directory;
    private final PermissionStore store;
    private final AssetStore assets;
    private final AssetScope scope;

    CatalogRoutes(DirectoryClient directory, PermissionStore store, AssetStore assets, AssetScope scope) {
        this.directory = directory;
        this.store = store;
        this.assets = assets;
        this.scope = scope;
    }

    @PostMapping("/sync")
    Map<String, Integer> sync(@RequestAttribute AdminActor actor) {
        actor.require(AdminActor.Role.PLATFORM);
        var servers = directory.scan();
        assets.sync(actor, servers);
        return Map.of("count", servers.size());
    }

    @GetMapping("/servers")
    List<AssetStore.ServiceRow> servers(@RequestAttribute AdminActor actor) {
        return assets.services(actor);
    }

    record Owner(String department, String owner) {}
    record Decision(Boolean approved) {}
    record Lifecycle(Boolean enabled) {}

    @PutMapping("/servers/{name}/owner")
    Map<String, Boolean> assign(@RequestAttribute AdminActor actor, @PathVariable String name, @RequestBody Owner body) {
        store.assign(actor, name, body.department(), body.owner());
        return Map.of("saved", true);
    }

    @GetMapping("/servers/{serverId}/tools")
    List<AssetStore.Tool> serverTools(@RequestAttribute AdminActor actor, @PathVariable String serverId) {
        var server = assets.services(actor).stream().filter(row -> row.id().equals(serverId))
                .findFirst().orElseThrow(AdminActor::denied);
        return tools(actor, server.name(), null, null, null);
    }

    @GetMapping("/tools")
    List<AssetStore.Tool> tools(@RequestAttribute AdminActor actor, @RequestParam(required=false) String server,
            @RequestParam(required=false) String department, @RequestParam(required=false) String name,
            @RequestParam(required=false) String review) {
        if (department != null) actor.check(department);
        if (server != null) assets.service(actor, server);
        return assets.tools(actor, directory.live()).stream()
                .filter(t -> server == null || t.asset().serverId().equals(server))
                .filter(t -> department == null || department.equals(t.department()))
                .filter(t -> name == null || t.name().contains(name))
                .filter(t -> review == null || review.equals(t.review())).toList();
    }

    @PostMapping("/tools/{server}/{tool}/review")
    Map<String, Boolean> decide(@RequestAttribute AdminActor actor, @PathVariable String server,
                                @PathVariable String tool, @RequestBody Decision decision) {
        store.decide(actor, server, tool, decision.approved());
        return Map.of("saved", true);
    }

    @PutMapping("/servers/{serverId}/tools/{toolName}/lifecycle")
    PermissionStore.Draft lifecycle(@RequestAttribute AdminActor actor, @PathVariable String serverId,
            @PathVariable String toolName, @RequestParam long expectedRevision, @RequestBody Lifecycle body) {
        return store.lifecycle(actor, expectedRevision, serverId, toolName, body.enabled());
    }

    @GetMapping("/gateway/status")
    JsonNode status() {
        JsonNode gateway;
        try {
            gateway = directory.status();
        } catch (ResponseStatusException unavailable) {
            gateway = JsonNodeFactory.instance.objectNode();
        }
        var current = store.latest();
        var result = JsonNodeFactory.instance.objectNode();
        for (var field : List.of("mode", "environment", "namespace", "loadedVersion", "syncResult", "lastFailure",
                "publishedAt", "loadedAt", "confirmedAt", "validUntil", "effective", "minimumVersion")) {
            if (gateway.hasNonNull(field)) result.set(field, gateway.get(field));
        }
        result.put("targetEnvironment", scope.environment()).put("targetNamespace", scope.namespace())
                .put("adminVersion", current.version());
        if (current.publishedAt() != null) result.put("adminPublishedAt", current.publishedAt().toString());
        return result.put("state", state(current, gateway));
    }

    private String state(PermissionStore.PublicationStatus current, JsonNode gateway) {
        String sync = gateway.path("syncResult").asText();
        if (!gateway.hasNonNull("mode")) return "GATEWAY_DOWN";
        if (!"ADMIN".equals(gateway.path("mode").asText())) return "NOT_APPLICABLE";
        if (!directory.matches(gateway)) return "FAILED";
        if ("EXPIRED".equals(sync) || "POLICY_EXPIRED".equals(sync)) return "EXPIRED";
        if ("ADMIN_UNAVAILABLE".equals(sync) || sync.startsWith("ADMIN_HTTP_5")) return "UNAVAILABLE";
        if ("WAITING".equals(sync) || "ADMIN_POLICY_NOT_PUBLISHED".equals(sync)) return "WAITING";
        if (!"IN_SYNC".equals(sync) || gateway.hasNonNull("lastFailure")) return "FAILED";
        long version = gateway.path("loadedVersion").asLong();
        if (version < current.version()) return "WAITING";
        if (version == 0 || version != current.version() || !current.tag().equals(gateway.path("validator").asText())
                || !gateway.path("effective").asBoolean() || !gateway.hasNonNull("confirmedAt")
                || !gateway.hasNonNull("validUntil")) return "FAILED";
        return java.time.Instant.now().isBefore(java.time.Instant.parse(gateway.path("validUntil").asText()))
                ? "EFFECTIVE" : "EXPIRED";
    }
}
