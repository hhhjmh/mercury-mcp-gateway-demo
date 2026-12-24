package demo.mercury.starter;

import java.net.SocketTimeoutException;
import java.net.http.HttpTimeoutException;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.TimeoutException;

import com.fasterxml.jackson.databind.ObjectMapper;
import demo.mercury.starter.ToolFailure.Code;
import io.modelcontextprotocol.json.schema.JsonSchemaValidator;
import io.modelcontextprotocol.server.McpSyncServerExchange;
import io.modelcontextprotocol.spec.McpSchema.CallToolRequest;
import io.modelcontextprotocol.spec.McpSchema.CallToolResult;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.ai.chat.model.ToolContext;
import org.springframework.ai.tool.ToolCallback;
import org.springframework.ai.tool.execution.ToolExecutionException;

/** 单次调用只使用栈上状态，身份不会绑定到工作线程或 MCP 会话。 */
final class ToolInvocation {
    private static final Logger log = LoggerFactory.getLogger(ToolInvocation.class);
    private static final ObjectMapper JSON = new ObjectMapper();
    private final JsonSchemaValidator validator = JsonSchemaValidator.getDefault();
    private final String server;
    private final String gateway;
    private final TrustedCallerVerifier verifier;
    private final DataAccessPolicy policy;

    ToolInvocation(String server, String gateway, TrustedCallerVerifier verifier, DataAccessPolicy policy) {
        this.server = server;
        this.gateway = gateway;
        this.verifier = verifier;
        this.policy = policy;
    }

    record Binding(ToolCallback callback, boolean open, Map<String, Object> input, Map<String, Object> output) {}

    CallToolResult call(Binding binding, McpSyncServerExchange exchange, CallToolRequest request) {
        long start = System.nanoTime();
        String id = UUID.randomUUID().toString();
        String tool = binding.callback().getToolDefinition().name();
        InvocationContext context = new InvocationContext(id, id, null, null, tool);
        String result = Code.INTERNAL_ERROR.name();
        try {
            if (!binding.open()) context = authenticate(exchange, request, id, tool);
            var arguments = request.arguments() == null ? Map.<String, Object>of() : request.arguments();
            if (!validator.validate(binding.input(), arguments).valid()) throw new ToolFailure(Code.INVALID_ARGUMENT);
            if (!binding.open() && !policy.allows(context, JSON.valueToTree(arguments))) {
                throw new ToolFailure(Code.ACCESS_DENIED);
            }
            String input = JSON.writeValueAsString(arguments);
            String text;
            try {
                text = binding.callback().call(input, new ToolContext(Map.of(InvocationContext.KEY, context)));
            } catch (IllegalArgumentException invalidBinding) {
                throw new ToolFailure(Code.INVALID_ARGUMENT);
            }
            var response = CallToolResult.builder().addTextContent(text).isError(false).meta(metadata(context));
            if (binding.output() != null) {
                Object structured = JSON.readValue(text, Object.class);
                if (structured == null || !validator.validate(binding.output(), structured).valid()) {
                    throw new ToolFailure(Code.INTERNAL_ERROR);
                }
                response.structuredContent(structured);
            }
            var success = response.build();
            result = "OK";
            return success;
        } catch (Exception failure) {
            result = classify(failure).name();
            String message = JSON.createObjectNode().put("code", result).put("requestId", id)
                    .put("traceId", context.traceId()).toString();
            return CallToolResult.builder().isError(true).addTextContent(message).meta(metadata(context)).build();
        } finally {
            var identity = context.identity();
            log.info("mcp requestId={} traceId={} server={} tool={} serviceId={} application={} user={} result={} elapsedUs={}",
                    id, context.traceId(), server, tool, context.serviceId(),
                    identity == null ? null : identity.application(), identity == null ? null : identity.userId(),
                    result, (System.nanoTime() - start) / 1000);
        }
    }

    private InvocationContext authenticate(McpSyncServerExchange exchange, CallToolRequest request,
            String id, String tool) {
        TrustedCallerVerifier.Caller caller;
        try {
            caller = verifier.verify(exchange, request);
        } catch (RuntimeException rejected) {
            throw new ToolFailure(Code.UNAUTHENTICATED);
        }
        if (caller == null || caller.identity() == null || !gateway.equals(caller.serviceId())) {
            throw new ToolFailure(Code.UNAUTHENTICATED);
        }
        var trace = caller.traceId();
        return new InvocationContext(id, trace != null && trace.matches("[A-Za-z0-9_.-]{1,128}") ? trace : id,
                caller.serviceId(), caller.identity(), tool);
    }

    private static Map<String, Object> metadata(InvocationContext context) {
        return Map.of("requestId", context.requestId(), "traceId", context.traceId());
    }

    private static Code classify(Exception error) {
        Throwable cause = error instanceof ToolExecutionException ? error.getCause() : error;
        if (error instanceof ToolExecutionException && cause instanceof com.fasterxml.jackson.core.JsonProcessingException) {
            return Code.INVALID_ARGUMENT;
        }
        if (cause instanceof ToolFailure failure) return failure.code();
        if (cause instanceof TimeoutException || cause instanceof HttpTimeoutException
                || cause instanceof SocketTimeoutException) return Code.TIMEOUT;
        return Code.INTERNAL_ERROR;
    }
}
