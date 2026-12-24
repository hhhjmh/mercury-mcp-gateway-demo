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
            SELECT draft_revision, draft_payload, published_version, published_draft_revision, workflow, draft_scope, review_note
            FROM permission_state WHERE id = 1
            """;
    private final JdbcClient jdbc;
    private final ObjectMapper json;

    PermissionStore(JdbcClient jdbc, ObjectMapper json) {
        this.jdbc = jdbc;
        this.json = json;
    }

    Draft draft(AdminActor actor) {
        State s = state(false);
        boolean visible = actor.platform() || actor.sees(s.scope());
        return new Draft(s.draftRevision(), visible && s.draftPayload() != null ? decode(s.draftPayload()) : null,
                visible ? s.workflow() : "LOCKED", visible ? s.scope() : null, visible ? s.note() : null);
    }

    @Transactional
    public Draft save(AdminActor actor, long expected, PermissionConfig config) {
        actor.require(AdminActor.Role.PLATFORM);
        State s = state(true);
        s.check(expected);
        return write(actor, s, config, "*");
    }

    private Draft write(AdminActor actor, State s, PermissionConfig config, String scope) {
        var next = new PermissionConfig(2, Math.incrementExact(s.publishedVersion()), null,
                config.expiresAt(), config.assets(), config.grants());
        long revision = Math.incrementExact(s.draftRevision());
        jdbc.sql("""
                UPDATE permission_state SET draft_revision=?, draft_payload=?, workflow='DRAFT',
                draft_scope=?, review_note=NULL WHERE id=1
                """).param(revision).param(encode(next)).param(scope).update();
        return draft(actor);
    }

    @Transactional
    public Draft transition(AdminActor actor, long revision, String stage, String note) {
        boolean submit = "PENDING_REVIEW".equals(stage);
        actor.require(submit ? AdminActor.Role.EDITOR : AdminActor.Role.REVIEWER);
        var s = state(true);
        s.check(revision);
        actor.check(s.scope());
        if (s.draftPayload() == null || !(submit ? List.of("DRAFT", "REJECTED").contains(s.workflow())
                : "PENDING_REVIEW".equals(s.workflow()) && List.of("APPROVED", "REJECTED").contains(stage))) {
            throw conflict("WRONG_STAGE");
        }
        if (!submit && (note == null || note.isBlank() || note.length() > 240
                || !note.matches("[\\p{L}\\p{N} ，。！？、_-]+"))) throw new IllegalArgumentException("INVALID_NOTE");
        jdbc.sql("UPDATE permission_state SET workflow=?, review_note=? WHERE id=1")
                .param(stage).param(note).update();
        review(actor, s, stage, note);
        return draft(actor);
    }

    private void review(AdminActor actor, State s, String stage, String note) {
        jdbc.sql("INSERT INTO policy_review(revision,stage,actor,department,note) VALUES(?,?,?,?,?)")
                .param(s.draftRevision()).param(stage).param(actor.id()).param(actor.department()).param(note).update();
    }

    @Transactional
    public PermissionConfig publish(AdminActor actor, long revision) {
        actor.require(AdminActor.Role.REVIEWER);
        State state = state(true);
        state.check(revision);
        actor.check(state.scope());
        if ("PUBLISHED".equals(state.workflow()) && revision == state.publishedDraftRevision()) {
            return version(state.publishedVersion());
        }
        if (!"APPROVED".equals(state.workflow())) throw conflict("APPROVAL_REQUIRED");
        var draft = decode(state.draftPayload());
        var published = draft.publish(Math.incrementExact(state.publishedVersion()), Instant.now());
        jdbc.sql("INSERT INTO permission_versions (version, published_at, payload) VALUES (?, ?, ?)")
                .param(published.version()).param(published.publishedAt().atOffset(ZoneOffset.UTC))
                .param(encode(published)).update();
        jdbc.sql("""
                UPDATE permission_state SET published_version=?, published_draft_revision=?, workflow='PUBLISHED'
                WHERE id=1
                """).param(published.version()).param(revision).update();
        review(actor, state, "PUBLISHED", null);
        return published;
    }

    static ResponseStatusException conflict(String reason) {
        return new ResponseStatusException(HttpStatus.CONFLICT, reason);
    }

    byte[] publishedBytes() {
        return jdbc.sql("""
                SELECT v.payload FROM permission_versions v JOIN permission_state s
                ON v.version = s.published_version WHERE s.id = 1 AND s.workflow <> 'LEGACY'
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
        var state = jdbc.sql(lock ? STATE + " FOR UPDATE" : STATE)
                .query((row, index) -> new State(row.getLong(1), row.getString(2), row.getLong(3), row.getLong(4),
                        row.getString(5), row.getString(6), row.getString(7))).single();
        if ("LEGACY".equals(state.workflow())) throw conflict("LEGACY_DATABASE");
        return state;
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

    record Draft(long revision, PermissionConfig config, String workflow, String scope, String note) {}
    record Version(long version, Instant publishedAt) {}
    private record State(long draftRevision, String draftPayload, long publishedVersion, long publishedDraftRevision,
                         String workflow, String scope, String note) {
        void check(long expected) {
            if (expected != draftRevision) throw conflict("STALE_REVISION");
        }
    }
}
