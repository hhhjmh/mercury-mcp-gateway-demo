package demo.mercury.gateway;

import java.time.Duration;
import java.util.List;
import java.util.Map;

import demo.mercury.permission.CallAudit.Outcome;
import demo.mercury.permission.CallAudit.Stage;
import demo.mercury.permission.McpIdentity;
import io.modelcontextprotocol.common.McpTransportContext;
import io.modelcontextprotocol.json.TypeRef;
import io.modelcontextprotocol.server.transport.WebMvcStreamableServerTransportProvider;
import io.modelcontextprotocol.spec.McpSchema;
import io.modelcontextprotocol.spec.McpStreamableServerSession;
import io.modelcontextprotocol.spec.McpStreamableServerTransport;
import io.modelcontextprotocol.spec.McpStreamableServerTransportProvider;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.web.servlet.function.RouterFunction;
import org.springframework.web.servlet.function.ServerResponse;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

/** 在 SDK 已解码的消息上检查权限，官方会话继续处理工具目录及调用。 */
final class PermissionTransport implements McpStreamableServerTransportProvider {
    static final String IDENTITY = "mercury.identity";
    private static final Logger log = LoggerFactory.getLogger(PermissionTransport.class);
    private static final TypeRef<McpSchema.CallToolRequest> TOOL_REQUEST = new TypeRef<>() { };

    private final WebMvcStreamableServerTransportProvider delegate;

    // Only the standalone GET listener is unbounded. Do not close POST response
    // streams or delete their SDK sessions while a dispatched call is draining.
    private final Map<McpStreamableServerTransport, Boolean> listeners = new java.util.WeakHashMap<>();
    private volatile boolean stopping;

    boolean stopping() {
        return stopping;
    }

    @org.springframework.context.event.EventListener(org.springframework.context.event.ContextClosedEvent.class)
    public void stopListening() {
        java.util.List<McpStreamableServerTransport> active;
        synchronized (listeners) {
            stopping = true;
            active = java.util.List.copyOf(listeners.keySet());
            listeners.clear();
        }
        log.info("MCP stream shutdown tracked={}", active.size());
        active.forEach(this::finish);
    }

    private void finish(McpStreamableServerTransport transport) {
        try {
            transport.close();
        } catch (RuntimeException failure) {
            log.warn("MCP listener shutdown failed type={}", failure.getClass().getSimpleName());
        }
    }

    private final ToolCatalog catalog;
    private final PermissionPolicy policy;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private AuditJournal journal;
    private java.util.function.Consumer<String> releaseSession = ignored -> {};

    void onSessionClosed(java.util.function.Consumer<String> callback) {
        releaseSession = callback;
    }

    PermissionTransport(WebMvcStreamableServerTransportProvider delegate, ToolCatalog catalog, PermissionPolicy policy) {
        this.delegate = delegate;
        this.catalog = catalog;
        this.policy = policy;
    }

    RouterFunction<ServerResponse> router() {
        return delegate.getRouterFunction();
    }

    @Override
    public void setSessionFactory(McpStreamableServerSession.Factory factory) {
        delegate.setSessionFactory(request -> {
            var init = factory.startSession(request);
            return new McpStreamableServerSession.McpStreamableServerSessionInit(
                    new AuthorizedSession(init.session(), request), init.initResult());
        });
    }

    @Override
    public List<String> protocolVersions() {
        return delegate.protocolVersions();
    }

    @Override
    public Mono<Void> notifyClients(String method, Object params) {
        return delegate.notifyClients(method, params);
    }

    @Override
    public Mono<Void> closeGracefully() {
        return delegate.closeGracefully();
    }

    private final class AuthorizedSession extends McpStreamableServerSession {
        private final McpStreamableServerSession session;

        AuthorizedSession(McpStreamableServerSession session, McpSchema.InitializeRequest request) {
            // 所有会话生命周期操作都转发，父类构造参数只用于保留 SDK 的会话类型。
            super(session.getId(), request.capabilities(), request.clientInfo(), Duration.ZERO, Map.of(), Map.of());
            this.session = session;
        }

        @Override
        public Mono<Void> responseStream(McpSchema.JSONRPCRequest request, McpStreamableServerTransport transport) {
            return Mono.deferContextual(context -> {
                var identityContext = context.getOrDefault(McpTransportContext.KEY, McpTransportContext.EMPTY);
                McpIdentity identity = identityContext.get(IDENTITY) instanceof McpIdentity principal ? principal : null;
                var snapshot = policy.access(catalog);
                var hop = (Admission.Hop) identityContext.get(Admission.KEY);
                if (McpSchema.METHOD_TOOLS_LIST.equals(request.method())) {
                    return session.responseStream(request, new ToolResponseTransport(transport, identity, snapshot, hop, null));
                }
                if (!McpSchema.METHOD_TOOLS_CALL.equals(request.method())) {
                    return session.responseStream(request, transport);
                }

                String tool;
                try {
                    var call = transport.unmarshalFrom(request.params(), TOOL_REQUEST);
                    tool = call == null ? null : call.name();
                } catch (IllegalArgumentException exception) {
                    tool = null;
                }
                var decision = snapshot.decide(identity, tool);
                var entry = tool == null ? null : snapshot.snapshot().tools().get(tool);
                var admission = new Admission(identity, entry == null
                        ? tool == null ? null : snapshot.available().get(tool) : entry.publication().asset(),
                        snapshot.version(), hop, journal);
                if (decision != PermissionPolicy.Decision.ALLOW) {
                    boolean offline = decision == PermissionPolicy.Decision.OFFLINE;
                    admission.audit(Stage.DENIED, offline ? Outcome.TOOL_OFFLINE : Outcome.NOT_AUTHORIZED, null);
                    var error = new McpSchema.JSONRPCResponse.JSONRPCError(offline ? -32002 : -32001,
                            offline ? "Tool is offline" : "Tool access denied",
                            Map.of("traceId", hop.traceId(), "requestId", hop.requestId()));
                    return transport.sendMessage(new McpSchema.JSONRPCResponse(request.jsonrpc(), request.id(),
                            null, error)).then(transport.closeGracefully());
                }
                admission.audit(Stage.ADMITTED, null, null);
                return session.responseStream(request, new ToolResponseTransport(transport, identity, snapshot, hop, admission))
                        .doFinally(signal -> admission.finish(admission.dispatched().get()
                                ? Outcome.RESULT_UNKNOWN : Outcome.INTERNAL_ERROR, null))
                        .contextWrite(ctx -> ctx.put(McpTransportContext.KEY, McpTransportContext.create(
                                Map.of(IDENTITY, identity, Admission.KEY, admission))));
            });
        }

        @Override
        public McpStreamableServerSessionStream listeningStream(McpStreamableServerTransport transport) {
            var stream = session.listeningStream(transport);
            synchronized (listeners) {
                if (!stopping) {
                    listeners.put(transport, Boolean.TRUE);
                    return stream;
                }
            }
            finish(transport);
            return stream;
        }

        @Override
        public Flux<McpSchema.JSONRPCMessage> replay(Object id) {
            return session.replay(id);
        }

        @Override
        public Mono<Void> accept(McpSchema.JSONRPCNotification notification) {
            return session.accept(notification);
        }

        @Override
        public Mono<Void> accept(McpSchema.JSONRPCResponse response) {
            return session.accept(response);
        }

        @Override
        public Mono<Void> sendNotification(String method, Object params) {
            return session.sendNotification(method, params);
        }

        @Override
        public Mono<Void> delete() {
            return session.delete().doOnSuccess(ignored -> releaseSession.accept(session.getId()));
        }

        @Override
        public Mono<Void> closeGracefully() {
            return session.closeGracefully().doFinally(ignored -> releaseSession.accept(session.getId()));
        }
    }

    private record ToolResponseTransport(McpStreamableServerTransport delegate, McpIdentity identity,
            PermissionPolicy.Access snapshot, Admission.Hop hop, Admission call) implements McpStreamableServerTransport {
        @Override
        public Mono<Void> sendMessage(McpSchema.JSONRPCMessage message) {
            return send(message, delegate::sendMessage);
        }

        @Override
        public Mono<Void> sendMessage(McpSchema.JSONRPCMessage message, String messageId) {
            return send(message, filtered -> delegate.sendMessage(filtered, messageId));
        }

        private Mono<Void> send(McpSchema.JSONRPCMessage message,
                                java.util.function.Function<McpSchema.JSONRPCMessage, Mono<Void>> sender) {
            if (!(message instanceof McpSchema.JSONRPCResponse response)) return sender.apply(message);
            if (call == null && response.result() instanceof McpSchema.ListToolsResult result) {
                var visible = result.tools().stream().filter(entry -> snapshot.allows(identity, entry.name())).toList();
                log.info("mcp list traceId={} requestId={} count={} policyVersion={}",
                        hop.traceId(), hop.requestId(), visible.size(), snapshot.version());
                return sender.apply(new McpSchema.JSONRPCResponse(response.jsonrpc(), response.id(),
                        new McpSchema.ListToolsResult(visible, result.nextCursor()), null));
            }
            if (call == null) {
                log.warn("mcp list traceId={} requestId={} outcome=PROTOCOL_ERROR", hop.traceId(), hop.requestId());
                return sender.apply(message);
            }
            var result = response.result() instanceof McpSchema.CallToolResult r && response.error() == null ? r : null;
            var outcome = GatewayResults.outcome(result);
            var id = result == null || result.meta() == null ? null : result.meta().get("requestId");
            String downstreamId = id instanceof String text && GatewayResults.validId(text)
                    && !hop.requestId().equals(text) ? text : null;
            return sender.apply(message).doOnSuccess(ignored -> call.finish(outcome, downstreamId));
        }

        @Override
        public <T> T unmarshalFrom(Object data, TypeRef<T> type) {
            return delegate.unmarshalFrom(data, type);
        }

        @Override
        public Mono<Void> closeGracefully() {
            return delegate.closeGracefully();
        }
    }
}
