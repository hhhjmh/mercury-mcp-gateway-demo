package demo.mercury.permission;

import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;

/** Both repositories use bound parameters. Only fixed names below enter SQL. */
public record AuditQuery(Instant from, Instant until, String application, String subjectRef,
                         String server, String tool, String operation, Long version, String outcome,
                         String traceId, String requestId, String actor, Integer page,
                         String eventKind, String subjectType, Long revision) {
    public AuditQuery {
        if (page == null) page = 1;
        if (page < 1 || page > 100000 || from != null && until != null && !from.isBefore(until)) {
            throw new IllegalArgumentException("INVALID_RANGE");
        }
    }

    public record Page(List<?> items, boolean more, int page) {}

    public record Calls(AuditQuery filter, String environment, String namespace, Instant ownedSince) {}

    public String clause(List<Object> args, boolean calls) {
        var sql = new StringBuilder();
        if (from != null) {
            sql.append(" AND recorded_at>=?");
            args.add(from.atOffset(ZoneOffset.UTC));
        }
        if (until != null) {
            sql.append(" AND recorded_at<?");
            args.add(until.atOffset(ZoneOffset.UTC));
        }
        where(sql, args, "application", application);
        where(sql, args, "subject_ref", subjectRef);
        if (calls) {
            where(sql, args, "trace_id", traceId);
            where(sql, args, "stage", operation);
        } else {
            where(sql, args, "event_kind", eventKind);
            where(sql, args, "subject_type", subjectType);
            where(sql, args, "revision", revision);
            where(sql, args, "actor", actor);
            where(sql, args, "operation", operation);
        }
        where(sql, args, "server_id", server);
        where(sql, args, "tool_name", tool);
        where(sql, args, "policy_version", version);
        where(sql, args, "outcome", outcome);
        where(sql, args, "request_id", requestId);
        sql.append(" ORDER BY recorded_at DESC,").append(calls ? "request_id,stage" : "event_id DESC")
                .append(" LIMIT 21 OFFSET ?");
        args.add(20 * (page - 1));
        return sql.toString();
    }

    private static void where(StringBuilder sql, List<Object> args, String column, Object value) {
        if (value != null && !"".equals(value)) {
            sql.append(" AND ").append(column).append("=?");
            args.add(value);
        }
    }

    public Page result(List<?> rows) {
        return new Page(rows.subList(0, Math.min(20, rows.size())), rows.size() > 20, page);
    }
}
