package demo.mercury.admin;

import demo.mercury.permission.*;
import java.security.MessageDigest;
import java.nio.charset.StandardCharsets;
import java.util.*;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.http.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.servlet.HandlerInterceptor;
import org.springframework.web.servlet.config.annotation.InterceptorRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

@SpringBootApplication
public class AdminServerApplication implements WebMvcConfigurer {
    public static void main(String[] args) {
        SpringApplication.run(AdminServerApplication.class, args);
    }

    private final String admin;
    private final String internal;

    AdminServerApplication(@Value("${mercury.admin.token}") String admin,
                           @Value("${mercury.admin.pull-key}") String internal,
                           @Value("${mercury.admin.gateway-key}") String catalog) {
        if (admin.isBlank() || internal.isBlank() || catalog.isBlank()
                || admin.equals(internal) || admin.equals(catalog) || internal.equals(catalog)) {
            throw new IllegalArgumentException("Three distinct management credentials required");
        }
        this.admin = admin;
        this.internal = internal;
    }

    @Override
    public void addInterceptors(InterceptorRegistry registry) {
        protect(registry, "/api/**", admin);
        protect(registry, "/internal/**", internal);
    }

    private static void protect(InterceptorRegistry registry, String pattern, String credential) {
        byte[] expected = ("Bearer " + credential).getBytes(StandardCharsets.UTF_8);
        registry.addInterceptor(new HandlerInterceptor() {
            @Override
            public boolean preHandle(HttpServletRequest req, HttpServletResponse res, Object handler) {
                res.setHeader("Cache-Control", "no-store");
                var headers = Collections.list(req.getHeaders("Authorization"));
                if (headers.size() == 1 && MessageDigest.isEqual(expected, headers.get(0).getBytes(StandardCharsets.UTF_8)))
                    return true;
                res.setStatus(401);
                return false;
            }
        }).addPathPatterns(pattern);
    }
}

@RestController
class Routes {
    private final PermissionStore store;
    private final DirectoryClient gateway;
    private final JdbcTemplate db;
    private final AssetScope scope;

    Routes(PermissionStore store, DirectoryClient gateway, JdbcTemplate db, AssetScope scope) {
        this.store = store;
        this.gateway = gateway;
        this.db = db;
        this.scope = scope;
    }

    @GetMapping("/internal/permissions/current")
    ResponseEntity<byte[]> snapshot(@RequestHeader(value="If-None-Match", required=false) String previous) {
        byte[] body = store.encode(store.current());
        String tag = PermissionConfigDocument.entityTag(body);
        if (tag.equals(previous)) return ResponseEntity.status(304).eTag(tag).build();
        return ResponseEntity.ok().eTag(tag).contentType(MediaType.APPLICATION_JSON).body(body);
    }

    @PostMapping("/internal/calls")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void append(@RequestBody CallAudit event) {
        var asset = event.asset();
        if (asset != null) scope.check(asset);
        db.update("""
                INSERT INTO mcp_call_log(env,ns,server_id,tool_name,application,subject_ref,outcome,
                trace_id,request_id,elapsed_us,policy_version) VALUES(?,?,?,?,?,?,?,?,?,?,?)
                """,scope.environment(), scope.namespace(), asset == null ? null : asset.serverId(),
                asset == null ? null : asset.originalToolName(), event.application(), event.subjectRef(),
                event.outcome().name(), event.traceId(), event.requestId(), event.elapsedUs(), event.policyVersion());
    }

    @GetMapping("/api/admin/view")
    PermissionStore.View view() { return store.view(); }

    @GetMapping("/api/admin/status")
    Object status() { return Map.of("status", gateway.status(), "tools", gateway.tools()); }

    @PostMapping("/api/admin/sync")
    void sync() { store.sync(gateway.tools()); }

    record Switch(long version, ToolAsset asset, Boolean published) {}
    record Change(long version, Grant grant) {}

    @PutMapping("/api/admin/tool")
    void tool(@RequestBody Switch change) {
        if (change.asset() == null || change.published() == null) throw new IllegalArgumentException();
        store.publish(change.version(), change.asset(), change.published());
    }

    @PutMapping("/api/admin/grant")
    void grant(@RequestBody Change change) { store.authorize(change.version(), change.grant(), false); }

    @PostMapping("/api/admin/revoke")
    void revoke(@RequestBody Change change) { store.authorize(change.version(), change.grant(), true); }

    @GetMapping("/api/admin/logs")
    Object logs(@RequestParam(defaultValue="false") boolean management,
                @RequestParam(defaultValue="0") int page,
                @RequestParam(defaultValue="") String keyword,
                @RequestParam(required=false) java.time.Instant since,
                @RequestParam(required=false) java.time.Instant until) {
        if (page < 0 || page > 100000 || keyword.length() > 160) throw new IllegalArgumentException();
        var sql = new StringBuilder(management ? "SELECT * FROM mcp_admin_log" : "SELECT * FROM mcp_call_log");
        sql.append(" WHERE env=? AND ns=?");
        var args = new ArrayList<Object>(List.of(scope.environment(), scope.namespace()));
        if (!keyword.isBlank()) {
            String fields = management ? "target,operation,actor" : "server_id,tool_name,application,subject_ref,outcome,trace_id,request_id";
            sql.append(" AND LOCATE(LOWER(?),LOWER(CONCAT_WS(' '," + fields + ")))>0");
            args.add(keyword);
        }
        if (since != null) { sql.append(" AND recorded_at>=?"); args.add(since); }
        if (until != null) { sql.append(" AND recorded_at<=?"); args.add(until); }
        sql.append(" ORDER BY id DESC LIMIT 50 OFFSET ?");
        args.add(page * 50);
        return db.queryForList(sql.toString(), args.toArray());
    }

    @ExceptionHandler(IllegalArgumentException.class)
    @ResponseStatus(HttpStatus.BAD_REQUEST)
    void invalid() {}

    @ExceptionHandler(org.springframework.web.client.RestClientException.class)
    @ResponseStatus(HttpStatus.SERVICE_UNAVAILABLE)
    void unavailable() {}
}
