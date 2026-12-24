package demo.mercury.admin;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Optional;

import com.fasterxml.jackson.databind.ObjectMapper;
import demo.mercury.permission.PermissionConfig;
import demo.mercury.permission.PermissionConfigDocument;
import demo.mercury.permission.ToolAsset;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

/** 草稿与已发布版本分开存储，发布在同一事务内更新指针。 */
@Service
class PermissionStore {
    private static final String STATE = """
            SELECT draft_revision, draft_payload, published_version, published_draft_revision
            FROM permission_state WHERE id = 1
            """;
    private final JdbcClient jdbc;
    private final ObjectMapper json;

    PermissionStore(JdbcClient jdbc, ObjectMapper json) {
        this.jdbc = jdbc;
        this.json = json;
    }

    Draft draft() {
        State state = state(false);
        if (state.draftPayload() == null) {
            throw missing("No draft");
        }
        return new Draft(state.draftRevision(), decode(state.draftPayload()));
    }

    @Transactional
    public Draft save(PermissionConfig config) {
        String payload = encode(config);
        long revision = state(true).draftRevision() + 1;
        jdbc.sql("UPDATE permission_state SET draft_revision = ?, draft_payload = ? WHERE id = 1")
                .param(revision).param(payload).update();
        return new Draft(revision, config);
    }

    @Transactional
    public PermissionConfig publish(long revision) {
        State state = state(true);
        if (state.draftPayload() == null) {
            throw missing("No draft");
        }
        if (revision != state.draftRevision()) {
            throw new ResponseStatusException(HttpStatus.CONFLICT, "Draft revision changed");
        }
        if (revision == state.publishedDraftRevision()) {
            return version(state.publishedVersion());
        }
        var draft = decode(state.draftPayload());
        var published = draft.publish(Math.incrementExact(state.publishedVersion()), Instant.now());
        jdbc.sql("INSERT INTO permission_versions (version, published_at, payload) VALUES (?, ?, ?)")
                .param(published.version()).param(published.publishedAt().atOffset(ZoneOffset.UTC))
                .param(encode(published)).update();
        jdbc.sql("UPDATE permission_state SET published_version = ?, published_draft_revision = ? WHERE id = 1")
                .param(published.version()).param(revision).update();
        return published;
    }

    /** 快捷上下架只修改当前发布版本，存在独立草稿时禁止代为发布。 */
    @Transactional
    public PermissionConfig lifecycle(ToolAsset asset, boolean enabled) {
        var state = state(true);
        if (state.draftRevision() != state.publishedDraftRevision()) {
            throw new ResponseStatusException(HttpStatus.CONFLICT, "Publish or revise the outstanding draft first");
        }
        var current = version(state.publishedVersion());
        var entries = new java.util.ArrayList<>(current.assets());
        var existing = entries.stream().filter(item -> item.asset().equals(asset)).findFirst()
                .orElseThrow(() -> missing("Declare the asset in a policy draft first"));
        if (existing.published() == enabled) return current;
        entries.set(entries.indexOf(existing), new PermissionConfig.Publication(asset, enabled, existing.exposure()));
        var next = new PermissionConfig(2, current.version(), null, current.expiresAt(), entries, current.grants());
        return publish(save(next).revision());
    }

    byte[] publishedBytes() {
        return jdbc.sql("""
                SELECT v.payload FROM permission_versions v JOIN permission_state s
                ON v.version = s.published_version WHERE s.id = 1
                """).query(String.class).optional().orElseThrow(() -> missing("No published policy"))
                .getBytes(StandardCharsets.UTF_8);
    }

    PermissionConfig current() {
        return version(state(false).publishedVersion());
    }

    PermissionConfig version(long version) {
        Optional<String> payload = jdbc.sql("SELECT payload FROM permission_versions WHERE version = ?")
                .param(version).query(String.class).optional();
        return decode(payload.orElseThrow(() -> missing("No published policy for this version")));
    }

    List<Version> versions() {
        return jdbc.sql("SELECT version, published_at FROM permission_versions ORDER BY version DESC")
                .query((row, index) -> new Version(row.getLong(1), row.getObject(2, OffsetDateTime.class).toInstant()))
                .list();
    }

    private State state(boolean lock) {
        return jdbc.sql(lock ? STATE + " FOR UPDATE" : STATE)
                .query((row, index) -> new State(row.getLong(1), row.getString(2), row.getLong(3), row.getLong(4)))
                .single();
    }

    private String encode(PermissionConfig config) {
        try {
            byte[] bytes = json.writeValueAsBytes(config);
            PermissionConfigDocument.fromJson(new ByteArrayInputStream(bytes));
            return new String(bytes, StandardCharsets.UTF_8);
        } catch (IOException exception) {
            throw new IllegalStateException("Cannot encode policy", exception);
        }
    }

    private PermissionConfig decode(String payload) {
        try {
            return PermissionConfigDocument.fromJson(new ByteArrayInputStream(payload.getBytes(StandardCharsets.UTF_8)));
        } catch (IOException | IllegalArgumentException exception) {
            throw new IllegalStateException("Stored policy is invalid", exception);
        }
    }

    private static ResponseStatusException missing(String reason) {
        return new ResponseStatusException(HttpStatus.NOT_FOUND, reason);
    }

    record Draft(long revision, PermissionConfig config) {}
    record Version(long version, Instant publishedAt) {}
    private record State(long draftRevision, String draftPayload, long publishedVersion, long publishedDraftRevision) {}
}
