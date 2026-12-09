package demo.mercury.admin;

import java.io.IOException;
import java.util.List;
import java.util.Map;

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

    @GetMapping({ADMIN + "/current", "/internal/permissions/current"})
    PermissionConfig current() {
        return store.current();
    }

    @GetMapping(ADMIN + "/draft")
    PermissionStore.Draft draft() {
        return store.draft();
    }

    @PutMapping(path = ADMIN + "/draft", consumes = "application/json")
    PermissionStore.Draft save(HttpServletRequest request) throws IOException {
        return store.save(PermissionConfigDocument.fromJson(request.getInputStream()));
    }

    @PostMapping(ADMIN + "/publish")
    PermissionConfig publish(@RequestParam long draftRevision) {
        return store.publish(draftRevision);
    }

    @GetMapping(ADMIN + "/versions")
    List<PermissionStore.Version> versions() {
        return store.versions();
    }

    @GetMapping(ADMIN + "/versions/{version}")
    PermissionConfig version(@PathVariable long version) {
        return store.version(version);
    }

    @ExceptionHandler(IllegalArgumentException.class)
    @ResponseStatus(HttpStatus.UNPROCESSABLE_ENTITY)
    Map<String, String> invalidPolicy(IllegalArgumentException error) {
        return Map.of("error", error.getMessage() == null ? "INVALID_POLICY" : error.getMessage());
    }
}
