package demo.mercury.gateway;

import java.util.UUID;
import java.util.concurrent.atomic.AtomicBoolean;

import demo.mercury.permission.McpIdentity;
import demo.mercury.permission.ToolAsset;
import org.springframework.web.servlet.function.ServerRequest;

/** Created once per HTTP request after entrance verification. No session or thread state. */
record Admission(McpIdentity identity, ToolAsset asset, long version, Hop hop, AtomicBoolean dispatched) {
    static final String KEY = "mercury.admission";

    record Hop(String traceId, String requestId, String parentRequestId, long started) {
        static Hop from(ServerRequest request) {
            var trace = validated(request, McpIdentity.TRACE_HEADER);
            return new Hop(trace == null ? UUID.randomUUID().toString() : trace, UUID.randomUUID().toString(),
                    validated(request, McpIdentity.REQUEST_HEADER), System.nanoTime());
        }

        private static String validated(ServerRequest request, String header) {
            var values = request.headers().header(header);
            return values.size() == 1 && values.get(0).matches("[0-9a-f-]{36}") ? values.get(0) : null;
        }
    }
}
