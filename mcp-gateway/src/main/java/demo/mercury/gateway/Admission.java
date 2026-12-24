package demo.mercury.gateway;

import java.util.UUID;
import java.util.concurrent.atomic.AtomicBoolean;

import demo.mercury.permission.CallAudit;
import demo.mercury.permission.CallAudit.Outcome;
import demo.mercury.permission.CallAudit.Stage;
import demo.mercury.permission.McpIdentity;
import demo.mercury.permission.ToolAsset;
import org.springframework.web.servlet.function.ServerRequest;

/** Created once per HTTP request after entrance verification. No session or thread state. */
record Admission(McpIdentity identity, ToolAsset asset, long version, Hop hop,
                 AtomicBoolean dispatched, AtomicBoolean completed) {
    static final String KEY = "mercury.admission";
    private static final org.slf4j.Logger log = org.slf4j.LoggerFactory.getLogger(Admission.class);

    // A local, per-process pseudonym permits correlation without retaining user IDs.
    private static final javax.crypto.SecretKey AUDIT_KEY = newAuditKey();

    private static javax.crypto.SecretKey newAuditKey() {
        try {
            return javax.crypto.KeyGenerator.getInstance("HmacSHA256").generateKey();
        } catch (java.security.GeneralSecurityException unavailable) {
            throw new IllegalStateException(unavailable);
        }
    }

    private String subjectRef() {
        if (identity == null || identity.userId() == null) return null;
        try {
            var mac = javax.crypto.Mac.getInstance("HmacSHA256");
            mac.init(AUDIT_KEY);
            byte[] subject = (identity.application() + "/" + identity.userId())
                    .getBytes(java.nio.charset.StandardCharsets.UTF_8);
            return java.util.HexFormat.of().formatHex(mac.doFinal(subject), 0, 16);
        } catch (java.security.GeneralSecurityException unavailable) {
            throw new IllegalStateException(unavailable);
        }
    }

    Admission(McpIdentity identity, ToolAsset asset, long version, Hop hop) {
        this(identity, asset, version, hop, new AtomicBoolean(), new AtomicBoolean());
    }

    synchronized boolean dispatch() {
        if (completed.get() || !dispatched.compareAndSet(false, true)) return false;
        audit(Stage.DISPATCHED, null, null);
        return true;
    }

    synchronized void finish(Outcome outcome, String downstreamId) {
        if (completed.compareAndSet(false, true)) audit(Stage.COMPLETED, outcome, downstreamId);
    }

    void audit(Stage stage, Outcome outcome, String downstreamId) {
        var event = new CallAudit(java.time.Instant.now(), hop.traceId(), hop.requestId(), hop.parentRequestId(),
                downstreamId, identity == null ? null : identity.application(),
                identity == null ? null : identity.userId() == null ? "APPLICATION" : "USER",
                subjectRef(), asset, version, stage, dispatched.get(), outcome, (System.nanoTime() - hop.started()) / 1000);
        log.info("mcp audit traceId={} requestId={} parentRequestId={} downstreamRequestId={} application={} "
                        + "principalKind={} subjectRef={} environment={} namespace={} server={} tool={} policyVersion={} "
                        + "stage={} dispatched={} outcome={} elapsedUs={}",
                event.traceId(), event.requestId(), event.parentRequestId(), event.downstreamRequestId(),
                event.application(), event.principalKind(), event.subjectRef(), asset == null ? null : asset.environment(),
                asset == null ? null : asset.namespace(), asset == null ? null : asset.serverId(),
                asset == null ? null : asset.originalToolName(), version, stage, event.dispatched(), outcome, event.elapsedUs());
    }

    record Hop(String traceId, String requestId, String parentRequestId, long started) {
        static Hop from(ServerRequest request) {
            var trace = validated(request, McpIdentity.TRACE_HEADER);
            return new Hop(trace == null ? UUID.randomUUID().toString() : trace, UUID.randomUUID().toString(),
                    validated(request, McpIdentity.REQUEST_HEADER), System.nanoTime());
        }

        private static String validated(ServerRequest request, String header) {
            var values = request.headers().header(header);
            return values.size() == 1 && values.get(0).matches("[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}") ? values.get(0) : null;
        }
    }
}
