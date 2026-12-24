package demo.mercury.gateway;

import java.net.URI;
import java.net.http.HttpTimeoutException;
import java.time.Duration;
import java.util.Map;
import java.util.concurrent.TimeoutException;

import com.alibaba.cloud.ai.mcp.nacos.service.NacosMcpOperationService;
import demo.mercury.permission.CallAudit.Outcome;
import demo.mercury.permission.GatewayToken;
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
    private final java.security.interfaces.RSAPrivateKey signingKey;
    private final String issuer;

    DownstreamCalls(NacosMcpOperationService nacos, @Value("${mercury.mcp.call-timeout-ms:10000}") long timeoutMs,
                    @Value("${MERCURY_GATEWAY_PRIVATE_KEY:}") String file,
                    @Value("${spring.ai.mcp.server.name}") String issuer) throws Exception {
        this.issuer = issuer;
        this.signingKey = file.isBlank() ? null : GatewayToken.privateKey(java.nio.file.Path.of(file));
        this.nacos = nacos;
        if (timeoutMs <= 0) throw new IllegalArgumentException("INVALID_CALL_TIMEOUT");
        this.timeout = Duration.ofMillis(timeoutMs);
    }

    CallToolResult invoke(ToolCatalog.Snapshot state, ToolAsset asset, Map<String, Object> output,
                          McpSyncServerExchange exchange, CallToolRequest request) {
        if (!(exchange.transportContext().get(Admission.KEY) instanceof Admission admission)
                || !asset.equals(admission.asset()) || !asset.gatewayName().equals(request.name())) {
            String fallback = java.util.UUID.randomUUID().toString();
            return GatewayResults.failure(Outcome.UNAUTHENTICATED, fallback, fallback);
        }
        var hop = admission.hop();
        try {
            if (Thread.currentThread().isInterrupted()) throw new InterruptedException();
            var transport = transport(state);
            var client = McpClient.sync(transport).requestTimeout(timeout).initializationTimeout(timeout)
                    .enableCallToolSchemaCaching(false).build();
            try {
                client.initialize();
                Map<String, Object> meta = signingKey == null ? Map.of() : Map.of(GatewayToken.FIELD,
                        GatewayToken.issue(signingKey, issuer, admission.identity(), asset, hop.traceId(),
                                hop.requestId(), admission.version(), java.time.Instant.now()));
                var call = new CallToolRequest(asset.originalToolName(), request.arguments(), meta);
                if (Thread.currentThread().isInterrupted()) throw new InterruptedException();
                if (!admission.dispatch()) {
                    return GatewayResults.failure(Outcome.RESULT_UNKNOWN, hop.traceId(), hop.requestId());
                }
                var result = client.callTool(call);
                if (signingKey != null && result != null) admission.evidence(result.meta());
                return GatewayResults.forward(result, output);
            } finally {
                try {
                    if (!client.closeGracefully()) {
                        org.slf4j.LoggerFactory.getLogger(getClass()).warn("MCP session cleanup timed out");
                        client.close();
                    }
                } catch (RuntimeException ignored) {
                    // A failed teardown cannot replace an explicit business result.
                    org.slf4j.LoggerFactory.getLogger(getClass()).warn("MCP session cleanup failed");
                }
            }
        } catch (Exception error) {
            return GatewayResults.failure(classify(error, admission.dispatched().get()), hop.traceId(), hop.requestId());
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
        var eligible = state.instances().stream().filter(ToolCatalog.Endpoint::eligible).toList();
        if (endpoint == null || eligible.isEmpty() || !state.routable()) {
            throw new IllegalStateException("NO_TRUSTED_ENDPOINT");
        }
        // A mixed pool can return a remote endpoint. Select once within the trusted snapshot before dispatch.
        int port = eligible.stream().filter(i -> i.ip().equals(endpoint.getAddress()) && i.port() == endpoint.getPort())
                .findFirst().orElseGet(() -> eligible.get(java.util.concurrent.ThreadLocalRandom.current()
                        .nextInt(eligible.size()))).port();
        var base = URI.create("http://127.0.0.1:" + port);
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
