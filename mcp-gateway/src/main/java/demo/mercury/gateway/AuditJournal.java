package demo.mercury.gateway;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.*;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.*;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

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
    private final AtomicLong failures = new AtomicLong();
    private final String url;
    private final SecretKeySpec key;
    private final String keyId;
    private final Thread writer = new Thread(this::drain, "mercury-audit");
    private volatile boolean closing;
    private volatile boolean ready;

    AuditJournal(@Value("${MERCURY_AUDIT_KEY_FILE:}") String file,
                 @Value("${MERCURY_AUDIT_DB:./data/mercury-calls-m6}") String database) {
        if (database.isBlank() || database.contains(";")) throw new IllegalArgumentException("INVALID_AUDIT_PATH");
        url = "jdbc:h2:file:" + Path.of(database).toAbsolutePath().normalize()
                + ";DB_CLOSE_ON_EXIT=FALSE;WRITE_DELAY=0;TRACE_LEVEL_FILE=0";
        SecretKeySpec secret = null;
        try {
            if (!file.isBlank() && Files.size(Path.of(file)) <= 128) {
                byte[] bytes = Base64.getDecoder().decode(Files.readString(Path.of(file)).strip());
                if (bytes.length == 32) secret = new SecretKeySpec(bytes, "HmacSHA256");
                Arrays.fill(bytes, (byte) 0);
            }
        } catch (Exception ignored) {
            // Never log the path, secret or parser exception.
        }
        key = secret;
        keyId = sign("mercury/audit/key-id/v1");
        if (keyId == null) LOG.warn("MCP audit subject correlation unavailable");
    }

    private String sign(String input) {
        if (key == null) return null;
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(key);
            return HexFormat.of().formatHex(mac.doFinal(input.getBytes(StandardCharsets.UTF_8)), 0, 16);
        } catch (java.security.GeneralSecurityException ignored) {
            return null;
        }
    }

    String subject(McpIdentity identity) {
        if (identity == null) return null;
        return sign("v1/" + (identity.userId() == null ? "app/" : "user/") + identity.application()
                + "/" + Objects.toString(identity.userId(), ""));
    }

    @PostConstruct
    void start() {
        writer.setDaemon(true);
        writer.start();
    }

    void append(CallAudit event) {
        if ((closing || !queue.offer(event)) && dropped.incrementAndGet() == 1) {
            LOG.warn("MCP audit queue overflow or closing");
        }
    }

    private Connection open() throws SQLException {
        return DriverManager.getConnection(url, "sa", "");
    }

    private void drain() {
        CallAudit pending = null;
        long delay = 250;
        while (!closing || pending != null || !queue.isEmpty()) {
            try (var connection = open(); var sql = connection.createStatement();
                 var schema = getClass().getResourceAsStream("/gateway-audit.sql")) {
                sql.execute(new String(Objects.requireNonNull(schema).readAllBytes(), StandardCharsets.UTF_8));
                ready = true;
                while (!closing || pending != null || !queue.isEmpty()) {
                    if (pending == null) pending = queue.poll(200, TimeUnit.MILLISECONDS);
                    if (pending == null) continue;
                    insert(connection, pending);
                    pending = null;
                    delay = 250;
                }
            } catch (InterruptedException stopped) {
                break;
            } catch (Exception failure) {
                ready = false;
                if (failures.incrementAndGet() == 1) LOG.warn("MCP audit storage unavailable, retrying");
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
                    e.downstreamRequestId(), e.application(), e.principalKind(), e.subjectRef(), keyId,
                    asset == null ? null : asset.environment(), asset == null ? null : asset.namespace(),
                    asset == null ? null : asset.serverId(), asset == null ? null : asset.originalToolName(),
                    e.policyVersion(), e.stage().name(), e.dispatched(), Objects.toString(e.outcome(), null), e.elapsedUs(), e.executed()));
            ps.executeUpdate();
        } catch (SQLException error) {
            if (!"23505".equals(error.getSQLState())) throw error;
        }
    }

    private static void bind(PreparedStatement ps, List<?> values) throws SQLException {
        for (int i = 0; i < values.size(); i++) ps.setObject(i + 1, values.get(i));
    }

    Map<String, Object> status() {
        return Map.of("ready", ready, "queued", queue.size(), "dropped", dropped.get(), "failures", failures.get(),
                "keyId", Objects.toString(keyId, "UNAVAILABLE"));
    }

    AuditQuery.Page query(AuditQuery.Calls request) throws SQLException {
        var values = new ArrayList<Object>();
        String where = " WHERE (environment=? AND ns=?)";
        values.add(request.environment());
        values.add(request.namespace());
        if (request.ownedSince() != null) {
            if (request.filter().server() == null || request.filter().server().isBlank()) throw new IllegalArgumentException();
            where += " AND recorded_at>=?";
            values.add(request.ownedSince().atOffset(ZoneOffset.UTC));
        } else {
            where = " WHERE ((environment=? AND ns=?) OR environment IS NULL)";
        }
        String sql = "SELECT * FROM call_audit" + where + request.filter().clause(values, true);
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
        closing = true;
        writer.join(3000);
        if (writer.isAlive()) {
            writer.interrupt();
            LOG.warn("MCP audit shutdown before drain completed");
        }
    }
}
