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
                 AtomicBoolean dispatched, AtomicBoolean completed, AuditJournal journal,
                 java.util.concurrent.atomic.AtomicReference<Boolean> execution) {
    static final String KEY = "mercury.admission";
    private static final org.slf4j.Logger log = org.slf4j.LoggerFactory.getLogger(Admission.class);

    Admission(McpIdentity identity, ToolAsset asset, long version, Hop hop) {
        this(identity, asset, version, hop, null);
    }

    Admission(McpIdentity identity, ToolAsset asset, long version, Hop hop, AuditJournal journal) {
        this(identity, asset, version, hop, new AtomicBoolean(), new AtomicBoolean(), journal, new java.util.concurrent.atomic.AtomicReference<>());
    }

    void evidence(java.util.Map<String, Object> meta) {
        if (meta != null && hop.traceId().equals(meta.get("traceId"))
                && hop.requestId().equals(meta.get("parentRequestId"))
                && meta.get("requestId") instanceof String requestId && GatewayResults.validId(requestId)
                && !requestId.equals(hop.requestId()) && !requestId.equals(hop.traceId())
                && meta.get("mercury/executed") instanceof Boolean executed) {
            execution.compareAndSet(null, executed);
        }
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
                journal == null ? null : journal.subject(identity), asset, version, stage, dispatched.get(), outcome, (System.nanoTime() - hop.started()) / 1000,
                stage == Stage.COMPLETED ? execution.get() : null);
        if (journal != null) journal.append(event);
        log.info("mcp audit traceId={} requestId={} parentRequestId={} downstreamRequestId={} application={} "
                        + "principalKind={} subjectRef={} environment={} namespace={} server={} tool={} policyVersion={} "
                        + "stage={} dispatched={} outcome={} elapsedUs={} executed={}",
                event.traceId(), event.requestId(), event.parentRequestId(), event.downstreamRequestId(),
                event.application(), event.principalKind(), event.subjectRef(), asset == null ? null : asset.environment(),
                asset == null ? null : asset.namespace(), asset == null ? null : asset.serverId(),
                asset == null ? null : asset.originalToolName(), version, stage, event.dispatched(), outcome, event.elapsedUs(), event.executed());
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
