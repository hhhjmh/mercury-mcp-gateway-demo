package demo.mercury.gateway;

import static demo.mercury.gateway.PhaseOneChecks.check;
import java.nio.file.Files;
import java.time.Instant;
import java.util.*;
import demo.mercury.permission.*;

/** NOT_RUN. Fresh temporary audit storage, executed only during M7. */
public final class M6Checks {
    public static void main(String[] args) throws Exception {
        var dir = Files.createTempDirectory("mercury-journal-");
        var secret = dir.resolve("fixture.key");
        var path = dir.resolve("events").toString();
        byte[] bytes = new byte[32];
        new java.security.SecureRandom().nextBytes(bytes);
        Files.writeString(secret, Base64.getEncoder().encodeToString(bytes));
        var user = new McpIdentity("fixture", "research", Set.of(), "app");
        var query = new AuditQuery(null, null, "app", null, "server", "tool", "COMPLETED", 9L,
                "TIMEOUT", "trace", "request", null, 1);
        var calls = new AuditQuery.Calls(query, "local", "public", null);
        try {
            var journal = new AuditJournal(secret.toString(), path);
            var subject = journal.subject(user);
            check(subject != null && !subject.contains(user.userId()), "pseudonym");
            check(!subject.equals(journal.subject(new McpIdentity("fixture", "research", Set.of(), "other"))), "app scope");
            check(!subject.equals(journal.subject(McpIdentity.applicationOnly("app"))), "kind");
            check(new AuditJournal("", path).subject(user) == null, "no cleartext fallback");
            journal.start();
            try {
                var e = new CallAudit(Instant.now(), "trace", "request", null, null, "app", "USER", subject,
                        new ToolAsset("local", "public", "server", "tool"), 9, CallAudit.Stage.COMPLETED,
                        true, CallAudit.Outcome.TIMEOUT, 200, null);
                journal.append(e);
                journal.append(e);
            } finally {
                journal.close();
            }
            var next = new AuditJournal(secret.toString(), path);
            check(subject.equals(next.subject(user)), "stable reference");
            check(next.query(calls).items().size() == 1, "deduplication and durability");
            check(next.query(new AuditQuery.Calls(query, "other", "public", null)).items().isEmpty(), "scope");
            new java.security.SecureRandom().nextBytes(bytes);
            Files.writeString(secret, Base64.getEncoder().encodeToString(bytes));
            check(!subject.equals(new AuditJournal(secret.toString(), path).subject(user)), "key rotation");
        } finally {
            Files.deleteIfExists(secret);
        }
    }
}
