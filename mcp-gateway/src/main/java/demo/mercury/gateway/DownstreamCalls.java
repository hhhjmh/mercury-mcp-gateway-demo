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
    private final ToolCatalog catalog;
    private final Duration timeout;
    private final java.security.interfaces.RSAPrivateKey signingKey;
    private final String issuer;

    DownstreamCalls(NacosMcpOperationService nacos, ToolCatalog catalog,
                    @Value("${mercury.mcp.call-timeout-ms:10000}") long timeoutMs,
                    @Value("${MERCURY_GATEWAY_PRIVATE_KEY:}") String file,
                    @Value("${spring.ai.mcp.server.name}") String issuer) throws Exception {
        this.issuer = issuer;
        this.signingKey = file.isBlank() ? null : GatewayToken.privateKey(java.nio.file.Path.of(file));
        this.nacos = nacos;
        this.catalog = catalog;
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
        boolean measure = Boolean.getBoolean("mercury.measure");
        long begin = System.nanoTime();
        String phase = "selection";
        String failure = "none";
        int selectedPort = 0;
        long selected = 0, checked = 0, built = 0, initialized = 0, verified = 0;
        long dispatched = 0, replied = 0, closed = 0;
        try {
            if (Thread.currentThread().isInterrupted()) throw new InterruptedException();
            var endpoint = nacos.selectEndpoint(state.server().getRemoteServerConfig().getServiceRef());
            if (endpoint == null) throw new IllegalStateException("NO_ENDPOINT");
            selected = System.nanoTime();
            phase = "firstCheck";
            var current = catalog.live(asset, state);
            int port = ToolCatalog.choose(current, endpoint.getAddress(), endpoint.getPort());
            checked = System.nanoTime();
            selectedPort = port;
            phase = "create";
            var transport = transport(current, port);
            var client = McpClient.sync(transport).requestTimeout(timeout).initializationTimeout(timeout)
                    .enableCallToolSchemaCaching(false).build();
            try {
                built = System.nanoTime();
                phase = "initialize";
                client.initialize();
                initialized = System.nanoTime();
                phase = "secondCheck";
                // Initialization can take seconds. Reconfirm this exact member before signing and dispatch.
                ToolCatalog.choose(catalog.live(asset, state), "127.0.0.1", port);
                verified = System.nanoTime();
                phase = "sign";
                Map<String, Object> meta = signingKey == null ? Map.of() : Map.of(GatewayToken.FIELD,
                        GatewayToken.issue(signingKey, issuer, admission.identity(), asset, hop.traceId(),
                                hop.requestId(), admission.version(), java.time.Instant.now()));
                var call = new CallToolRequest(asset.originalToolName(), request.arguments(), meta);
                if (Thread.currentThread().isInterrupted()) throw new InterruptedException();
                if (!admission.dispatch()) {
                    return GatewayResults.failure(Outcome.RESULT_UNKNOWN, hop.traceId(), hop.requestId());
                }
                phase = "dispatch";
                dispatched = System.nanoTime();
                var result = client.callTool(call);
                replied = System.nanoTime();
                phase = "reply";
                if (signingKey != null && result != null && GatewayResults.outcome(result) != Outcome.UNAUTHENTICATED) {
                    admission.evidence(result.meta());
                }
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
                closed = System.nanoTime();
            }
        } catch (Exception error) {
            failure = error.getClass().getSimpleName();
            return GatewayResults.failure(classify(error, admission.dispatched().get()), hop.traceId(), hop.requestId());
        } finally {
            if (measure) {
                org.slf4j.LoggerFactory.getLogger(getClass()).info(
                        "mcp timing trace={} request={} phase={} failure={} port={} select={} check={} create={} init={} verify={} dispatch={} reply={} close={} end={}",
                        hop.traceId(), hop.requestId(), phase, failure, selectedPort,
                        micros(begin, selected), micros(begin, checked), micros(begin, built),
                        micros(begin, initialized), micros(begin, verified), micros(begin, dispatched),
                        micros(begin, replied), micros(begin, closed), micros(begin, System.nanoTime()));
            }
        }
    }

    private static long micros(long start, long mark) {
        return mark == 0 ? -1 : (mark - start) / 1000;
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

    private McpClientTransport transport(ToolCatalog.Snapshot state, int port) throws Exception {
        var config = state.server().getRemoteServerConfig();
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
