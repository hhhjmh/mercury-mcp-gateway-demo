package demo.mercury.gateway;

import java.net.URI;
import java.net.http.HttpTimeoutException;
import java.time.Duration;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.TimeoutException;

import com.alibaba.cloud.ai.mcp.nacos.service.NacosMcpOperationService;
import demo.mercury.gateway.GatewayResults.Outcome;
import demo.mercury.permission.ToolAsset;
import io.modelcontextprotocol.client.McpClient;
import io.modelcontextprotocol.client.transport.HttpClientSseClientTransport;
import io.modelcontextprotocol.client.transport.HttpClientStreamableHttpTransport;
import io.modelcontextprotocol.client.transport.customizer.McpSyncHttpClientRequestCustomizer;
import io.modelcontextprotocol.server.McpSyncServerExchange;
import io.modelcontextprotocol.spec.McpClientTransport;
import io.modelcontextprotocol.spec.McpError;
import io.modelcontextprotocol.spec.McpSchema.CallToolRequest;
import io.modelcontextprotocol.spec.McpSchema.CallToolResult;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/** One selection and one independent SDK session per admitted invocation. */
@Component
final class DownstreamCalls {
    private final NacosMcpOperationService nacos;
    private final Duration timeout;

    DownstreamCalls(NacosMcpOperationService nacos, @Value("${mercury.mcp.call-timeout-ms:10000}") long timeoutMs) {
        this.nacos = nacos;
        if (timeoutMs <= 0) throw new IllegalArgumentException("INVALID_CALL_TIMEOUT");
        this.timeout = Duration.ofMillis(timeoutMs);
    }

    CallToolResult invoke(ToolCatalog.Snapshot state, ToolAsset asset, Map<String, Object> output,
                          McpSyncServerExchange exchange, CallToolRequest request) {
        String id = UUID.randomUUID().toString();
        boolean dispatched = false;
        try {
            var transport = transport(state);
            var client = McpClient.sync(transport).requestTimeout(timeout).initializationTimeout(timeout)
                    .enableCallToolSchemaCaching(false).build();
            try {
                client.initialize();
                var call = new CallToolRequest(asset.originalToolName(), request.arguments(), Map.of());
                dispatched = true;
                return GatewayResults.forward(client.callTool(call), output);
            } finally {
                try {
                    client.closeGracefully();
                } catch (RuntimeException ignored) {
                    // A failed teardown cannot replace an explicit business result.
                    org.slf4j.LoggerFactory.getLogger(getClass()).warn("MCP session cleanup failed");
                }
            }
        } catch (Exception error) {
            return GatewayResults.failure(classify(error, dispatched), id, id);
        }
    }

    static Outcome classify(Exception error, boolean dispatched) {
        for (Throwable cause = error; cause != null; cause = cause.getCause()) {
            if (cause instanceof InterruptedException) Thread.currentThread().interrupt();
            if (cause instanceof TimeoutException || cause instanceof HttpTimeoutException
                    || cause instanceof java.net.SocketTimeoutException) return Outcome.TIMEOUT;
            if (cause instanceof McpError mcp && mcp.getJsonRpcError() != null) return Outcome.PROTOCOL_ERROR;
        }
        return dispatched ? Outcome.RESULT_UNKNOWN : Outcome.DOWNSTREAM_ERROR;
    }

    private McpClientTransport transport(ToolCatalog.Snapshot state) throws Exception {
        var config = state.server().getRemoteServerConfig();
        var endpoint = nacos.selectEndpoint(config.getServiceRef());
        if (endpoint == null || !"127.0.0.1".equals(endpoint.getAddress()) || endpoint.getPort() < 1
                || endpoint.getPort() > 65535) throw new IllegalStateException("NO_TRUSTED_ENDPOINT");
        var base = URI.create("http://127.0.0.1:" + endpoint.getPort());
        String path = config.getExportPath();
        McpSyncHttpClientRequestCustomizer sameOrigin = (builder, method, uri, body, context) -> {
            if (!base.getScheme().equals(uri.getScheme()) || !base.getAuthority().equals(uri.getAuthority())) {
                throw new IllegalArgumentException("ENDPOINT_CHANGED");
            }
        };
        if ("mcp-sse".equals(state.server().getProtocol())) {
            return HttpClientSseClientTransport.builder(base.toString()).sseEndpoint(path)
                    .connectTimeout(timeout).httpRequestCustomizer(sameOrigin).build();
        }
        return HttpClientStreamableHttpTransport.builder(base.toString()).endpoint(path)
                .connectTimeout(timeout).resumableStreams(false).httpRequestCustomizer(sameOrigin).build();
    }
}
