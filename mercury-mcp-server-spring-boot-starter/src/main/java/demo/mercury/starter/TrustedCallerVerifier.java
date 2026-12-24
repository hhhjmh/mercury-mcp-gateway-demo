package demo.mercury.starter;

import demo.mercury.permission.McpIdentity;
import io.modelcontextprotocol.server.McpSyncServerExchange;
import io.modelcontextprotocol.spec.McpSchema.CallToolRequest;

/** 实现方必须先校验来源、服务凭据、完整性及时效。禁止直接采信参数或 _meta。 */
@FunctionalInterface
public interface TrustedCallerVerifier {
    Caller verify(McpSyncServerExchange exchange, CallToolRequest request);

    record Caller(String serviceId, McpIdentity identity, String traceId, String parentRequestId, long policyVersion) {
        public Caller(String serviceId, McpIdentity identity, String traceId) {
            this(serviceId, identity, traceId, null, 0);
        }
    }
}
