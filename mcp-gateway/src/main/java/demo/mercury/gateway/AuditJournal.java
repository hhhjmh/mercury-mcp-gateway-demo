package demo.mercury.gateway;

import demo.mercury.permission.CallAudit;
import demo.mercury.permission.McpIdentity;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.time.Duration;

/** 仅记录终态和拒绝。存储故障不改变业务执行结果，也不触发业务重试。 */
@Component
final class AuditJournal {
    private final com.fasterxml.jackson.databind.ObjectMapper json;
    private final Path file;
    private final HttpClient client;
    private final URI endpoint;
    private final String key;

    AuditJournal(com.fasterxml.jackson.databind.ObjectMapper json,
                 @Value("${mercury.mcp.permission.mode}") String mode,
                 @Value("${mercury.mcp.permission.admin-url}") String url,
                 @Value("${mercury.mcp.permission.admin-pull-key}") String key,
                 @Value("${MERCURY_CALL_LOG:./logs/calls.jsonl}") String path) throws Exception {
        this.json = json;
        this.key = key;
        file = Path.of(path).toAbsolutePath();
        if ("ADMIN".equals(mode)) {
            endpoint = URI.create(url).resolve("/internal/calls");
            client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(1)).build();
        } else {
            Files.createDirectories(file.getParent());
            client = null;
            endpoint = null;
        }
    }

    String subject(McpIdentity identity) {
        return identity.userId() == null ? identity.application() : identity.userId();
    }

    void append(CallAudit event) {
        if (event.outcome() == null) return;
        try {
            String body = json.writeValueAsString(event);
            if (client == null) {
                synchronized (this) {
                    Files.writeString(file, body + System.lineSeparator(), StandardOpenOption.CREATE, StandardOpenOption.APPEND);
                }
                return;
            }
            var req = HttpRequest.newBuilder(endpoint).timeout(Duration.ofSeconds(1))
                    .header("Authorization", "Bearer " + key).header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofString(body)).build();
            if (client.send(req, HttpResponse.BodyHandlers.discarding()).statusCode() != 204)
                throw new IllegalStateException();
        } catch (Exception e) {
            if (e instanceof InterruptedException) Thread.currentThread().interrupt();
            org.slf4j.LoggerFactory.getLogger(getClass()).warn("Audit write failed requestId={}", event.requestId());
        }
    }
}
