package demo.mercury.gateway;

import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.sql.*;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.*;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;
import demo.mercury.permission.AuditSubjects;

import demo.mercury.permission.AuditQuery;
import demo.mercury.permission.CallAudit;
import demo.mercury.permission.McpIdentity;
import jakarta.annotation.PostConstruct;
import jakarta.annotation.PreDestroy;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/** Single writer. No database or network wait in the admission path. */
@Component
final class AuditJournal {
    private static final org.slf4j.Logger LOG = org.slf4j.LoggerFactory.getLogger(AuditJournal.class);
    private final ArrayBlockingQueue<CallAudit> queue = new ArrayBlockingQueue<>(4096);
    private final AtomicLong dropped = new AtomicLong();
    private final AtomicLong rejectedClosing = new AtomicLong();
    private final AtomicLong persisted = new AtomicLong();
    private final AtomicLong failures = new AtomicLong();
    private final String url;
    private final AuditSubjects subjects;
    private final AtomicLong permanentFailures = new AtomicLong();
    private final AtomicLong duplicates = new AtomicLong();
    private volatile String lastFailure = "NONE";
    private volatile String lastSuccessAt = "";
    private volatile boolean inFlight;
    private final Thread writer = new Thread(this::drain, "mercury-audit");
    private volatile boolean closing;
    private volatile boolean ready;

    AuditJournal(@Value("${MERCURY_AUDIT_KEY_FILE:}") String file,
                 @Value("${MERCURY_AUDIT_DB:./data/mercury-calls-m6}") String database) {
        if (database.isBlank() || database.contains(";")) throw new IllegalArgumentException("INVALID_AUDIT_PATH");
        url = "jdbc:h2:file:" + Path.of(database).toAbsolutePath().normalize()
                + ";DB_CLOSE_ON_EXIT=FALSE;WRITE_DELAY=0;TRACE_LEVEL_FILE=0";
        subjects = new AuditSubjects(file);
        if (subjects.keyId() == null) LOG.warn("MCP audit subject correlation unavailable");
    }

    String subject(McpIdentity identity) {
        return subjects.subject(identity);
    }

    @PostConstruct
    void start() {
        writer.setDaemon(true);
        writer.start();
    }

    synchronized void append(CallAudit event) {
        if (!closing && queue.offer(event)) return;
        if (closing) rejectedClosing.incrementAndGet();
        if (dropped.incrementAndGet() == 1) {
            lastFailure = "QUEUE_FULL_OR_CLOSING";
            LOG.warn("MCP audit queue overflow or closing");
        }
    }

    private Connection open() throws SQLException {
        return DriverManager.getConnection(url, "sa", "");
    }

    private static void initialize(Connection db) throws Exception {
        try (var sql = db.createStatement(); var schema = AuditJournal.class.getResourceAsStream("/gateway-audit.sql")) {
            sql.execute(new String(Objects.requireNonNull(schema).readAllBytes(), StandardCharsets.UTF_8));
            boolean upgrade;
            try (var rs = sql.executeQuery("SELECT downstream_id FROM call_audit WHERE 1=0")) {
                upgrade = rs.getMetaData().getPrecision(1) < 128;
            }
            if (upgrade) sql.execute("ALTER TABLE call_audit ALTER COLUMN downstream_id VARCHAR(128)");
        }
    }

    private enum Failure { STORAGE, DATA, UNKNOWN }

    private static Failure classify(Exception error) {
        if (error instanceof SQLTransientException || error instanceof SQLRecoverableException) return Failure.STORAGE;
        if (error instanceof SQLException sql) {
            String state = Objects.toString(sql.getSQLState(), "");
            if (state.startsWith("22") || state.startsWith("23")) return Failure.DATA;
            if (state.startsWith("08") || state.startsWith("40") || state.startsWith("53")
                    || state.startsWith("58") || Set.of("90007", "90028", "90067", "90098").contains(state)) return Failure.STORAGE;
        }
        return Failure.UNKNOWN;
    }

    private void drain() {
        CallAudit pending = null;
        long delay = 250;
        int unknown = 0;
        while (!closing || pending != null || !queue.isEmpty()) {
            try (var connection = open()) {
                initialize(connection);
                ready = true;
                while (!closing || pending != null || !queue.isEmpty()) {
                    if (pending == null) pending = queue.poll(200, TimeUnit.MILLISECONDS);
                    if (pending == null) continue;
                    inFlight = true;
                    try {
                        insert(connection, pending);
                        lastSuccessAt = java.time.Instant.now().toString();
                    } catch (Exception failure) {
                        var kind = classify(failure);
                        if (kind == Failure.STORAGE || kind == Failure.UNKNOWN && ++unknown < 3) throw failure;
                        // Quarantine a single bad event. Never print driver messages or input values.
                        lastFailure = kind == Failure.DATA ? "PERMANENT_DATA" : "UNKNOWN_RETRY_EXHAUSTED";
                        failures.incrementAndGet();
                        permanentFailures.incrementAndGet();
                        String id = pending.requestId();
                        LOG.warn("MCP audit isolated reason={} requestId={} stage={}", lastFailure,
                                id != null && id.matches("[0-9a-f-]{36}") ? id : "UNAVAILABLE", pending.stage());
                    }
                    pending = null;
                    inFlight = false;
                    unknown = 0;
                    delay = 250;
                }
            } catch (InterruptedException stopped) {
                break;
            } catch (Exception failure) {
                ready = false;
                failures.incrementAndGet();
                lastFailure = unknown > 0 ? "UNKNOWN_RETRY" : "STORAGE_RETRY";
                if (delay == 250) LOG.warn("MCP audit unavailable, retrying reason={}", lastFailure);
                try {
                    Thread.sleep(delay);
                } catch (InterruptedException stopped) {
                    break;
                }
                delay = Math.min(5000, delay * 2);
            }
        }
    }

    private void insert(Connection db, CallAudit e) throws SQLException {
        var asset = e.asset();
        try (var ps = db.prepareStatement("INSERT INTO call_audit VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)")) {
            bind(ps, Arrays.asList(e.time().atOffset(ZoneOffset.UTC), e.traceId(), e.requestId(), e.parentRequestId(),
                    e.downstreamRequestId(), e.application(), e.principalKind(), e.subjectRef(), subjects.keyId(),
                    asset == null ? null : asset.environment(), asset == null ? null : asset.namespace(),
                    asset == null ? null : asset.serverId(), asset == null ? null : asset.originalToolName(),
                    e.policyVersion(), e.stage().name(), e.dispatched(), Objects.toString(e.outcome(), null), e.elapsedUs(), e.executed()));
            ps.executeUpdate();
            persisted.incrementAndGet();
        } catch (SQLException error) {
            if (!"23505".equals(error.getSQLState())) throw error;
            duplicates.incrementAndGet();
        }
    }

    private static void bind(PreparedStatement ps, List<?> values) throws SQLException {
        for (int i = 0; i < values.size(); i++) ps.setObject(i + 1, values.get(i));
    }

    Map<String, Object> status() {
        return Map.of("ready", ready, "queued", queue.size() + (inFlight ? 1 : 0), "dropped", dropped.get(),
                "failures", failures.get(), "duplicates", duplicates.get(), "permanentFailures", permanentFailures.get(),
                "lastFailure", lastFailure, "lastSuccessAt", lastSuccessAt,
                "keyId", Objects.toString(subjects.keyId(), "UNAVAILABLE"));
    }

    static String querySql(AuditQuery.Calls request, List<Object> values) {
        String where = " WHERE (environment=? AND ns=?)";
        values.add(request.environment());
        values.add(request.namespace());
        if (request.ownedSince() != null) {
            if (request.filter().server() == null || request.filter().server().isBlank()) throw new IllegalArgumentException();
            // A late completion belongs to the admission, not to the server's new owner.
            // Missing admission evidence (e.g. queue overflow) fails closed for departments.
            where += """
                     AND recorded_at>=? AND (stage IN ('DENIED','ADMITTED') OR
                         (stage IN ('DISPATCHED','COMPLETED') AND EXISTS (
                             SELECT 1 FROM call_audit admission
                             WHERE admission.request_id=call_audit.request_id AND admission.stage='ADMITTED'
                               AND admission.trace_id=call_audit.trace_id
                               AND admission.environment=call_audit.environment AND admission.ns=call_audit.ns
                               AND admission.server_id=call_audit.server_id AND admission.tool_name=call_audit.tool_name
                               AND admission.policy_version=call_audit.policy_version AND admission.recorded_at>=?
                         )))
                    """;
            var since = request.ownedSince().atOffset(ZoneOffset.UTC);
            values.add(since);
            values.add(since);
        } else {
            where = " WHERE ((environment=? AND ns=?) OR environment IS NULL)";
        }
        return "SELECT * FROM call_audit" + where + request.filter().clause(values, true);
    }

    AuditQuery.Page query(AuditQuery.Calls request) throws SQLException {
        var values = new ArrayList<Object>();
        String sql = querySql(request, values);
        try (var db = open(); var ps = db.prepareStatement(sql)) {
            bind(ps, values);
            try (var rs = ps.executeQuery()) {
                var rows = new ArrayList<Map<String, Object>>();
                while (rs.next()) {
                    var row = new LinkedHashMap<String, Object>();
                    var meta = rs.getMetaData();
                    for (int i = 1; i <= meta.getColumnCount(); i++) {
                        Object v = rs.getObject(i);
                        if (v instanceof OffsetDateTime time) v = time.toInstant().toString();
                        row.put(meta.getColumnName(i).toLowerCase(Locale.ROOT), v);
                    }
                    rows.add(row);
                }
                return request.filter().result(rows);
            }
        }
    }

    @PreDestroy
    void close() throws InterruptedException {
        synchronized (this) { closing = true; }
        writer.join(3000);
        if (writer.isAlive()) {
            writer.interrupt();
            LOG.warn("MCP audit shutdown before drain completed");
            writer.join(200);
        }
        LOG.info("MCP audit shutdown queued={} inFlight={} overflow={} rejectedClosing={} persisted={} "
                        + "duplicates={} permanent={} writerAlive={}",
                queue.size(), inFlight, dropped.get() - rejectedClosing.get(), rejectedClosing.get(),
                persisted.get(), duplicates.get(), permanentFailures.get(), writer.isAlive());
    }
}
