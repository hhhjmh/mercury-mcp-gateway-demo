package demo.mercury.gateway;

import static demo.mercury.gateway.PhaseOneChecks.check;
import java.nio.file.Files;
import java.time.Instant;
import java.util.*;
import demo.mercury.permission.*;

/** NOT_RUN. Fresh temporary audit storage, executed only during M7. */
public final class M6Checks {
    private static void ownership(java.nio.file.Path dir, java.nio.file.Path key) throws Exception {
        var writer = new AuditJournal(key.toString(), dir.resolve("ownership").toString());
        var cut = Instant.parse("2026-01-01T00:00:00Z");
        var asset = new ToolAsset("local", "public", "server", "tool");
        writer.start();
        try {
            for (String id : List.of("old", "new", "orphan", "mismatch", "denied")) {
                for (var stage : CallAudit.Stage.values()) {
                    if ((stage == CallAudit.Stage.DENIED) != id.equals("denied")) continue;
                    boolean admission = stage == CallAudit.Stage.ADMITTED;
                    if (admission && id.equals("orphan")) continue;
                    var at = admission && id.equals("old") ? cut.minusSeconds(1) : cut;
                    String trace = admission && id.equals("mismatch") ? "another" : id;
                    writer.append(new CallAudit(at, trace, id, "parent", null, "app", "USER", null,
                            asset, 9, stage, !admission && !id.equals("denied"), null, 1, null));
                }
            }
        } finally { writer.close(); }
        var query = new AuditQuery(null,null,null,null,"server",null,null,null,null,null,null,null,1,null,null,null);
        var all = writer.query(new AuditQuery.Calls(query, "local", "public", null));
        check(all.items().size() == 12, "platform retains all historical and partial rows");
        var department = writer.query(new AuditQuery.Calls(query, "local", "public", cut));
        var visible = new HashSet<String>();
        for (var item : department.items()) {
            var row = (Map<?, ?>) item;
            visible.add(row.get("request_id") + "/" + row.get("stage"));
        }
        check(visible.equals(Set.of("new/ADMITTED", "new/DISPATCHED", "new/COMPLETED",
                "denied/DENIED", "mismatch/ADMITTED")), "department admission boundary");
    }

    public static void main(String[] args) throws Exception {
        var dir = Files.createTempDirectory("mercury-journal-");
        var secret = dir.resolve("fixture.key");
        var path = dir.resolve("events").toString();
        byte[] bytes = new byte[32];
        new java.security.SecureRandom().nextBytes(bytes);
        Files.writeString(secret, Base64.getEncoder().encodeToString(bytes));
        var user = new McpIdentity("fixture", "research", Set.of(), "app");
        var query = new AuditQuery(null, null, "app", null, "server", "tool", "COMPLETED", 9L,
                "TIMEOUT", "trace", "request", null, 1, null, null, null);
        var calls = new AuditQuery.Calls(query, "local", "public", null);
        try {
            ownership(dir, secret);
            recovery(dir, secret, user);
            var journal = new AuditJournal(secret.toString(), path);
            var subject = journal.subject(user);
            check(subject != null && !subject.contains(user.userId()), "pseudonym");
            check(!subject.equals(journal.subject(new McpIdentity("fixture", "research", Set.of(), "other"))), "app scope");
            check(!subject.equals(journal.subject(McpIdentity.applicationOnly("app"))), "kind");
            check(new AuditJournal("", path).subject(user) == null, "no cleartext fallback");
            check(subject.equals(new AuditSubjects(secret.toString()).subject(new Grant(
                    new ToolAsset("local", "public", "server", "tool"), "app", Grant.SubjectType.USER,
                    "fixture", null, null, true))), "user grant and caller pseudonym");
            journal.start();
            try {
                var e = new CallAudit(Instant.now(), "trace", "request", null, null, "app", "USER", subject,
                        new ToolAsset("local", "public", "server", "tool"), 9, CallAudit.Stage.COMPLETED,
                        true, CallAudit.Outcome.TIMEOUT, 200, null);
                journal.append(e);
                journal.append(e);
                var row = new CallAudit(Instant.now(), "trace", "bad".repeat(33), null, null, "app", "USER", subject,
                        e.asset(), 9, CallAudit.Stage.COMPLETED, true, CallAudit.Outcome.TIMEOUT, 200, null);
                journal.append(row);
                journal.append(new CallAudit(Instant.now(), "trace", "boundary", null, "x".repeat(128),
                        "a".repeat(256), "USER", subject, e.asset(), 9, CallAudit.Stage.COMPLETED, true,
                        CallAudit.Outcome.SUCCESS, 200, true));
            } finally {
                journal.close();
            }
            var status = journal.status();
            check(status.get("duplicates").equals(1L) && status.get("permanentFailures").equals(1L)
                    && status.get("dropped").equals(0L), "duplicate and permanent failure accounting");
            var next = new AuditJournal(secret.toString(), path);
            check(subject.equals(next.subject(user)), "stable reference");
            check(next.query(calls).items().size() == 1, "deduplication and durability");
            var boundary = new AuditQuery(null, null, null, null, null, null, null, null, null, null,
                    "boundary", null, 1, null, null, null);
            var rows = next.query(new AuditQuery.Calls(boundary, "local", "public", null)).items();
            check(rows.size() == 1 && "x".repeat(128).equals(((Map<?, ?>) rows.get(0)).get("downstream_id")),
                    "128-character ID after poison event");
            check(GatewayResults.validId("x".repeat(128)) && !GatewayResults.validId("x".repeat(129)), "ID bound");
            check(next.query(new AuditQuery.Calls(query, "other", "public", null)).items().isEmpty(), "scope");
            new java.security.SecureRandom().nextBytes(bytes);
            Files.writeString(secret, Base64.getEncoder().encodeToString(bytes));
            check(!subject.equals(new AuditJournal(secret.toString(), path).subject(user)), "key rotation");
        } finally {
            Files.deleteIfExists(secret);
        }
    }

    private static void recovery(java.nio.file.Path dir, java.nio.file.Path secret, McpIdentity user) throws Exception {
        var blocked = Files.createFile(dir.resolve("blocked"));
        var path = blocked.resolve("journal").toString();
        var journal = new AuditJournal(secret.toString(), path);
        var hop = new Admission.Hop("trace", "request", "parent", System.nanoTime());
        var call = new Admission(user, new ToolAsset("local","public","server","tool"), 10, hop, journal);
        call.evidence(Map.of("traceId","other","parentRequestId","request","requestId","down","mercury/executed",true));
        check(call.execution().get() == null, "invalid trace cannot supply execution evidence");
        call.evidence(Map.of("traceId","trace","parentRequestId","wrong","requestId","down","mercury/executed",true));
        check(call.execution().get() == null, "invalid parent");
        call.finish(CallAudit.Outcome.RESULT_UNKNOWN, null);
        journal.start();
        try {
            for (int i=0; i<100 && journal.status().get("failures").equals(0L); i++) Thread.sleep(50);
            check(!journal.status().get("failures").equals(0L), "storage outage visible");
            Files.delete(blocked);
            Files.createDirectory(blocked);
            for (int i=0; i<200 && journal.status().get("lastSuccessAt").equals(""); i++) Thread.sleep(50);
            check(journal.status().get("ready").equals(true) && !journal.status().get("lastSuccessAt").equals(""),
                    "storage recovered");
            var filter = new AuditQuery(null,null,null,null,null,null,"COMPLETED",10L,null,null,"request",null,1,null,null,null);
            var rows = journal.query(new AuditQuery.Calls(filter,"local","public",null)).items();
            check(rows.size()==1 && ((Map<?,?>)rows.get(0)).get("executed")==null, "unknown remains unknown");
        } finally {
            journal.close();
        }
    }
}
