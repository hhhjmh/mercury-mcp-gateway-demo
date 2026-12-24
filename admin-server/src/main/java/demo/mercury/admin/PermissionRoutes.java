package demo.mercury.admin;

import java.io.IOException;
import java.util.List;
import org.springframework.web.bind.annotation.RequestAttribute;
import org.springframework.web.bind.annotation.RequestBody;

import demo.mercury.permission.PermissionConfig;
import demo.mercury.permission.PermissionConfigDocument;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

@RestController
class PermissionRoutes {
    private static final String ADMIN = "/api/admin/policy";
    private final PermissionStore store;

    PermissionRoutes(PermissionStore store) {
        this.store = store;
    }

    @GetMapping(value = "/internal/permissions/current", produces = "application/json")
    org.springframework.http.ResponseEntity<byte[]> snapshot(HttpServletRequest request) {
        if (request.getAttribute("actor") != null) throw AdminActor.denied();
        var bytes = store.publishedBytes();
        String tag = PermissionConfigDocument.entityTag(bytes);
        boolean unchanged = tag.equals(request.getHeader("If-None-Match"));
        return org.springframework.http.ResponseEntity.status(unchanged ? 304 : 200)
                .eTag(tag).header("Cache-Control", "private, no-store")
                .body(unchanged ? null : bytes);
    }

    @GetMapping(ADMIN + "/current")
    PermissionConfig current(@RequestAttribute AdminActor actor) {
        return store.read(actor, null);
    }

    @GetMapping(ADMIN + "/draft")
    PermissionStore.Draft draft(@RequestAttribute AdminActor actor) {
        return store.draft(actor);
    }

    @PutMapping(path = ADMIN + "/draft", consumes = "application/json")
    PermissionStore.Draft save(@RequestAttribute AdminActor actor, @RequestParam long expectedRevision,
                               HttpServletRequest request) throws IOException {
        actor.require(AdminActor.Role.PLATFORM);
        return store.save(actor, expectedRevision, PermissionConfigDocument.fromJson(request.getInputStream()));
    }

    @PutMapping(path = ADMIN + "/tool", consumes = "application/json")
    PermissionStore.Draft patch(@RequestAttribute AdminActor actor, @RequestParam long expectedRevision,
                                HttpServletRequest request) throws IOException {
        return store.patch(actor, expectedRevision, PermissionConfigDocument.fromJson(request.getInputStream()));
    }

    @PostMapping(ADMIN + "/submit")
    PermissionStore.Draft submit(@RequestAttribute AdminActor actor, @RequestParam long draftRevision) {
        return store.transition(actor, draftRevision, "PENDING_REVIEW", null);
    }

    record Decision(Boolean approved, String note) {}

    @PostMapping(ADMIN + "/review")
    PermissionStore.Draft review(@RequestAttribute AdminActor actor, @RequestParam long draftRevision,
                                 @RequestBody Decision decision) {
        if (decision.approved() == null) throw new IllegalArgumentException("DECISION_REQUIRED");
        return store.transition(actor, draftRevision, decision.approved() ? "APPROVED" : "REJECTED", decision.note());
    }

    @PostMapping(ADMIN + "/publish")
    PermissionConfig publish(@RequestAttribute AdminActor actor, @RequestParam long draftRevision) {
        return store.publish(actor, draftRevision);
    }

    @GetMapping(ADMIN + "/versions")
    List<PermissionStore.Version> versions(@RequestAttribute AdminActor actor) {
        return store.versions(actor);
    }

    @GetMapping(ADMIN + "/versions/{version}")
    PermissionConfig version(@RequestAttribute AdminActor actor, @PathVariable long version) {
        return store.read(actor, version);
    }
}
