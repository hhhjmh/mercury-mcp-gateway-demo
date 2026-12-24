package demo.mercury.starter;

import demo.mercury.permission.McpIdentity;
import org.springframework.ai.chat.model.ToolContext;

/** 只在单次调用中显式传递。公开方法的 serviceId 和 identity 为空。 */
public record InvocationContext(String requestId, String traceId, String serviceId,
        McpIdentity identity, String toolName, String parentRequestId, long policyVersion) {
    public InvocationContext(String requestId, String traceId, String serviceId, McpIdentity identity, String toolName) {
        this(requestId, traceId, serviceId, identity, toolName, null, 0);
    }

    static final String KEY = InvocationContext.class.getName();

    public static InvocationContext from(ToolContext context) {
        return (InvocationContext) context.getContext().get(KEY);
    }
}
