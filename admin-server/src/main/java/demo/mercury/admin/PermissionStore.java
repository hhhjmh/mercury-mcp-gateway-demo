package demo.mercury.admin;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Optional;
import java.util.function.Predicate;

import com.fasterxml.jackson.databind.ObjectMapper;
import demo.mercury.permission.Grant;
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

    private final AssetStore assets;
    private final AssetScope target;
    private final DirectoryClient directory;
    private final ManagementAudit audit;

    PermissionStore(JdbcClient jdbc, ObjectMapper json, AssetStore assets, AssetScope target, DirectoryClient directory,
                    ManagementAudit audit) {
        this.audit = audit;
        this.assets = assets;
        this.target = target;
        this.directory = directory;
        this.jdbc = jdbc;
        this.json = json;
    }

    @Transactional
    public Draft draft(AdminActor actor) {
        State s = state(true);
        boolean visible = actor.sees(s.scope()) || !pending(s);
        return new Draft(s.draftRevision(), project(actor, base(s), 0),
                visible ? s.workflow() : "LOCKED", actor.sees(s.scope()) ? s.scope() : null, actor.sees(s.scope()) ? s.note() : null);
    }

    @Transactional
    public Draft save(AdminActor actor, long expected, PermissionConfig config) {
        actor.require(AdminActor.Role.PLATFORM);
        State s = state(true);
        s.check(expected);
        return write(actor, s, config, "*");
    }

    private Draft write(AdminActor actor, State s, PermissionConfig config, String scope) {
        directory.requireOnline();
        validate(config);
        var next = new PermissionConfig(2, Math.incrementExact(s.publishedVersion()), null,
                config.expiresAt(), config.assets(), config.grants());
        long revision = Math.incrementExact(s.draftRevision());
        jdbc.sql("""
                UPDATE permission_state SET draft_revision=?, draft_payload=?, workflow='DRAFT',
                draft_scope=?, review_note=NULL WHERE id=1
                """).param(revision).param(encode(next)).param(scope).update();
        audit.changes(actor, base(s), next, assets.allTools());
        audit.record(actor, scope, "DRAFT_SAVE", null, null, "assets=" + next.assets().size());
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
        directory.requireOnline();
        if (!"REJECTED".equals(stage)) validate(base(s));
        jdbc.sql("UPDATE permission_state SET workflow=?, review_note=? WHERE id=1")
                .param(stage).param(note).update();
        review(actor, s, stage, note);
        audit.record(actor, s.scope(), stage, null, null, "POLICY");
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
            return project(actor, version(state.publishedVersion()), state.publishedVersion());
        }
        if (!"APPROVED".equals(state.workflow())) throw conflict("APPROVAL_REQUIRED");
        var draft = decode(state.draftPayload());
        directory.requireOnline();
        validate(draft);
        var published = draft.publish(Math.incrementExact(state.publishedVersion()), Instant.now());
        jdbc.sql("INSERT INTO permission_versions (version, published_at, payload) VALUES (?, ?, ?)")
                .param(published.version()).param(published.publishedAt().atOffset(ZoneOffset.UTC))
                .param(encode(published)).update();
        jdbc.sql("""
                UPDATE permission_state SET published_version=?, published_draft_revision=?, workflow='PUBLISHED'
                WHERE id=1
                """).param(published.version()).param(revision).update();
        review(actor, state, "PUBLISHED", null);
        assets.freeze(published.version());
        audit.published(actor, revision, state.publishedVersion() == 0 ? null : version(state.publishedVersion()),
                published, assets.allTools());
        audit.record(actor, state.scope(), "PUBLISHED", null, null, "POLICY");
        return project(actor, published, published.version());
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

    PermissionConfig read(AdminActor actor, Long number) {
        var state = state(false);
        long value = number == null ? state.publishedVersion() : number;
        return project(actor, version(value), value);
    }

    private boolean pending(State s) {
        return s.draftRevision() != s.publishedDraftRevision();
    }

    private PermissionConfig base(State s) {
        return s.draftPayload() == null ? new PermissionConfig(2, 1, null, null, List.of(), List.of())
                : decode(s.draftPayload());
    }

    private PermissionConfig project(AdminActor actor, PermissionConfig config, long version) {
        if (actor.platform()) return config;
        var owned = assets.services(actor).stream().map(AssetStore.ServiceRow::name)
                .collect(java.util.stream.Collectors.toSet());
        if (version > 0) owned.retainAll(assets.owners(version, actor.department()));
        return new PermissionConfig(2, config.version(), config.publishedAt(), config.expiresAt(),
                config.assets().stream().filter(item -> owned.contains(item.asset().serverId())).toList(),
                config.grants().stream().filter(item -> owned.contains(item.asset().serverId())).toList());
    }

    private void validate(PermissionConfig config) {
        var approved = assets.allTools();
        var granted = config.grants().stream().map(Grant::asset).collect(java.util.stream.Collectors.toSet());
        for (var entry : config.assets()) {
            var key = entry.asset();
            target.check(key);
            var tool = approved.get(key);
            if (tool == null || tool.department() == null || (!"APPROVED".equals(tool.review())
                    && (entry.published() || entry.exposure() || granted.contains(key)))) {
                throw new IllegalArgumentException("REVIEW_REQUIRED");
            }
        }
    }

    @Transactional
    public Draft patch(AdminActor actor, long expected, PermissionConfig patch) {
        actor.require(AdminActor.Role.EDITOR);
        if (patch.assets().size() != 1 || patch.expiresAt() != null || patch.publishedAt() != null) {
            throw new IllegalArgumentException("SINGLE_ASSET_REQUIRED");
        }
        var s = state(true);
        s.check(expected);
        var publication = patch.assets().get(0);
        return merge(actor, s, publication, patch.grants());
    }

    private Draft merge(AdminActor actor, State s, PermissionConfig.Publication publication, List<Grant> rules) {
        var key = publication.asset();
        var tool = assets.index(actor).get(key);
        if (tool == null || tool.department() == null) throw AdminActor.denied();
        if (pending(s)) actor.check(s.scope());
        var scope = !pending(s) || tool.department().equals(s.scope()) ? tool.department() : "*";
        var prior = base(s);
        var entries = new java.util.ArrayList<>(prior.assets());
        entries.removeIf(row -> row.asset().equals(key));
        entries.add(publication);
        var grants = new java.util.ArrayList<>(prior.grants());
        grants.removeIf(row -> row.asset().equals(key));
        grants.addAll(rules);
        return write(actor, s, new PermissionConfig(2, 1, null, prior.expiresAt(), entries, grants), scope);
    }

    @Transactional
    public Draft lifecycle(AdminActor actor, long expected, String id, String name, Boolean enabled) {
        actor.require(AdminActor.Role.EDITOR);
        if (enabled == null) throw new IllegalArgumentException();
        var s = state(true);
        s.check(expected);
        var server = assets.services(actor).stream().filter(row -> row.id().equals(id)).toList();
        if (server.size() != 1) throw AdminActor.denied();
        var key = target.asset(server.get(0).name(), name);
        var config = base(s);
        var entry = config.assets().stream().filter(item -> key.equals(item.asset())).findFirst()
                .orElseThrow(() -> missing("Unknown publication"));
        return merge(actor, s, new PermissionConfig.Publication(key, enabled, entry.exposure()),
                config.grants().stream().filter(rule -> rule.asset().equals(key)).toList());
    }

    private boolean governs(PermissionConfig policy, Predicate<ToolAsset> match) {
        return policy.assets().stream().anyMatch(p -> match.test(p.asset()) && (p.published() || p.exposure()))
                || policy.grants().stream().anyMatch(g -> match.test(g.asset()));
    }

    private void requireClosed(State s, Predicate<ToolAsset> match) {
        if (governs(base(s), match) || s.publishedVersion() > 0 && governs(version(s.publishedVersion()), match)) {
            throw conflict("REVOKE_HIDE_AND_UNPUBLISH_FIRST");
        }
        // The caller holds the publication row lock until ownership or review changes commit.
        // A never-governed asset has no older Admin grant to revoke.
        if (s.publishedVersion() <= 1) return;
        boolean previous;
        long start = System.nanoTime();
        int[] scanned = {0};
        try (var history = jdbc.sql("""
                SELECT payload FROM permission_versions WHERE version < ? ORDER BY version DESC
                """).param(s.publishedVersion()).query(String.class).stream()) {
            previous = history.anyMatch(payload -> {
                scanned[0]++;
                return governs(decode(payload), match);
            });
        }
        long read = System.nanoTime();
        try {
            if (previous) directory.confirmRevocation(latest());
        } finally {
            if (Boolean.getBoolean("mercury.measure")) {
                org.slf4j.LoggerFactory.getLogger(getClass()).info(
                        "history timing version={} scanned={} scanUs={} confirm={} confirmUs={}",
                        s.publishedVersion(), scanned[0], (read - start) / 1000,
                        previous, (System.nanoTime() - read) / 1000);
            }
        }
    }

    @Transactional
    public void assign(AdminActor actor, String name, String department, String owner) {
        actor.require(AdminActor.Role.PLATFORM);
        State s = state(true);
        var server = assets.service(actor, name);
        if (!java.util.Objects.equals(server.department(), department)) {
            if (server.department() != null && pending(s)) throw conflict("DRAFT_OPEN");
            requireClosed(s, key -> key.serverId().equals(name));
            assets.reset(name);
        }
        assets.assign(name, department, owner);
        audit.record(actor, department, server.department() == null ? "ASSIGN" : "OWNER_CHANGE", name, null,
                "department=" + department);
    }

    @Transactional
    public void decide(AdminActor actor, String server, String name, Boolean approved) {
        actor.require(AdminActor.Role.REVIEWER);
        State s = state(true);
        var key = target.asset(server, name);
        var tool = assets.index(actor).get(key);
        if (tool == null || tool.department() == null) throw AdminActor.denied();
        if (approved == null || approved && !tool.discovered()) throw new IllegalArgumentException();
        if (!approved) requireClosed(s, key::equals);
        assets.review(key, approved ? "APPROVED" : "REJECTED");
        audit.record(actor, tool.department(), approved ? "TOOL_APPROVE" : "TOOL_REJECT", server, name, "REVIEW");
    }

    record PublicationStatus(long version, Instant publishedAt, String tag) {}

    PublicationStatus latest() {
        var s = state(false);
        if (s.publishedVersion() == 0) return new PublicationStatus(0, null, null);
        String payload = jdbc.sql("SELECT payload FROM permission_versions WHERE version=?")
                .param(s.publishedVersion()).query(String.class).single();
        return new PublicationStatus(s.publishedVersion(), decode(payload).publishedAt(),
                PermissionConfigDocument.entityTag(payload.getBytes(StandardCharsets.UTF_8)));
    }

    PermissionConfig version(long version) {
        Optional<String> payload = jdbc.sql("SELECT payload FROM permission_versions WHERE version = ?")
                .param(version).query(String.class).optional();
        return decode(payload.orElseThrow(() -> missing("No published policy for this version")));
    }

    List<Version> versions(AdminActor actor) {
        state(false);
        return jdbc.sql("SELECT version, published_at FROM permission_versions ORDER BY version DESC")
                .query((row, index) -> new Version(row.getLong(1), row.getObject(2, OffsetDateTime.class).toInstant()))
                .list().stream().filter(v -> actor.platform() || !assets.owners(v.version(), actor.department()).isEmpty()).toList();
    }

    private State state(boolean lock) {
        long start = System.nanoTime();
        var state = jdbc.sql(lock ? STATE + " FOR UPDATE" : STATE)
                .query((row, index) -> new State(row.getLong(1), row.getString(2), row.getLong(3), row.getLong(4),
                        row.getString(5), row.getString(6), row.getString(7))).single();
        if (lock && Boolean.getBoolean("mercury.measure")
                && org.springframework.transaction.support.TransactionSynchronizationManager.isSynchronizationActive()) {
            long acquired = System.nanoTime();
            org.springframework.transaction.support.TransactionSynchronizationManager.registerSynchronization(
                    new org.springframework.transaction.support.TransactionSynchronization() {
                        public void afterCompletion(int status) {
                            org.slf4j.LoggerFactory.getLogger(PermissionStore.class).info(
                                    "state timing version={} acquireUs={} heldUs={} completion={} epoch={}",
                                    state.publishedVersion(), (acquired - start) / 1000,
                                    (System.nanoTime() - acquired) / 1000, status, System.currentTimeMillis());
                        }
                    });
        }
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
