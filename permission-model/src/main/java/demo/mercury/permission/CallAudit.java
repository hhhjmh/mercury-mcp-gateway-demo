package demo.mercury.permission;

import java.time.Instant;

/** Credential-free projection. Null execution means no correlated service evidence. No arguments or results. */
public record CallAudit(Instant time, String traceId, String requestId, String parentRequestId,
        String downstreamRequestId, String application, String principalKind, String subjectRef, ToolAsset asset, long policyVersion,
        Stage stage, boolean dispatched, Outcome outcome, long elapsedUs, Boolean executed) {
    public enum Stage { DENIED, ADMITTED, DISPATCHED, COMPLETED }

    public enum Outcome {
        SUCCESS, INVALID_ARGUMENT, UNAUTHENTICATED, ACCESS_DENIED, BUSINESS_ERROR,
        DOWNSTREAM_ERROR, TIMEOUT, RESULT_UNKNOWN, PROTOCOL_ERROR, INTERNAL_ERROR, TOOL_OFFLINE, NOT_AUTHORIZED
    }
}
