package demo.mercury.gateway;

import java.time.Duration;
import java.util.List;
import java.util.Map;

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

    private final ToolCatalog catalog;
    private final PermissionPolicy policy;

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
                if (McpSchema.METHOD_TOOLS_LIST.equals(request.method())) {
                    return session.responseStream(request, new ToolResponseTransport(transport, identity, snapshot, null));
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
                if (decision == PermissionPolicy.Decision.DENIED) {
                    log.info("mcp audit identity={} application={} operation=tools/call tool={} outcome=denied policyVersion={}", auditUser(identity), auditApp(identity), tool, snapshot.version());
                    var error = new McpSchema.JSONRPCResponse.JSONRPCError(-32001, "Tool access denied", null);
                    return transport.sendMessage(new McpSchema.JSONRPCResponse(request.jsonrpc(), request.id(),
                            null, error)).then(transport.closeGracefully());
                }
                if (decision == PermissionPolicy.Decision.OFFLINE) {
                    log.info("mcp audit identity={} application={} operation=tools/call tool={} outcome=denied reason=TOOL_OFFLINE policyVersion={}",
                            auditUser(identity), auditApp(identity), tool, snapshot.version());
                    var error = new McpSchema.JSONRPCResponse.JSONRPCError(-32002, "Tool is offline", null);
                    return transport.sendMessage(new McpSchema.JSONRPCResponse(request.jsonrpc(), request.id(),
                            null, error)).then(transport.closeGracefully());
                }
                log.info("mcp audit identity={} application={} operation=tools/call tool={} outcome=admitted policyVersion={}",
                        auditUser(identity), identity.application(), tool, snapshot.version());
                var admission = new Admission(identity, snapshot.available().get(tool), snapshot.version(),
                        (Admission.Hop) identityContext.get(Admission.KEY), new java.util.concurrent.atomic.AtomicBoolean());
                return session.responseStream(request, new ToolResponseTransport(transport, identity, snapshot, tool))
                        .contextWrite(ctx -> ctx.put(McpTransportContext.KEY, McpTransportContext.create(
                                Map.of(IDENTITY, identity, Admission.KEY, admission))));
            });
        }

        @Override
        public McpStreamableServerSessionStream listeningStream(McpStreamableServerTransport transport) {
            return session.listeningStream(transport);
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
            return session.delete();
        }

        @Override
        public Mono<Void> closeGracefully() {
            return session.closeGracefully();
        }
    }

    private static String auditApp(McpIdentity identity) {
        return identity == null ? null : identity.application();
    }

    private static String auditUser(McpIdentity identity) {
        return identity == null ? null : identity.userId() == null ? "application/" + identity.application() : identity.userId();
    }

    private record ToolResponseTransport(McpStreamableServerTransport delegate, McpIdentity identity,
                                         PermissionPolicy.Access snapshot, String tool) implements McpStreamableServerTransport {
        @Override
        public Mono<Void> sendMessage(McpSchema.JSONRPCMessage message) {
            return delegate.sendMessage(applyPermissionAndAudit(message));
        }

        @Override
        public Mono<Void> sendMessage(McpSchema.JSONRPCMessage message, String messageId) {
            return delegate.sendMessage(applyPermissionAndAudit(message), messageId);
        }

        private McpSchema.JSONRPCMessage applyPermissionAndAudit(McpSchema.JSONRPCMessage message) {
            if (message instanceof McpSchema.JSONRPCResponse response) {
                if (tool == null && response.result() instanceof McpSchema.ListToolsResult result) {
                    var visible = result.tools().stream()
                            .filter(entry -> snapshot.allows(identity, entry.name())).toList();
                    log.info("mcp audit identity={} application={} operation=tools/list outcome=success count={} policyVersion={}",
                            auditUser(identity), auditApp(identity), visible.size(), snapshot.version());
                    return new McpSchema.JSONRPCResponse(response.jsonrpc(), response.id(),
                            new McpSchema.ListToolsResult(visible, result.nextCursor()), null);
                }
                if (tool == null) {
                    log.info("mcp audit identity={} application={} operation=tools/list outcome=failed policyVersion={}", auditUser(identity), auditApp(identity), snapshot.version());
                } else {
                    var outcome = response.result() instanceof McpSchema.CallToolResult result
                            ? GatewayResults.outcome(result) : GatewayResults.Outcome.PROTOCOL_ERROR;
                    log.info("mcp audit identity={} application={} operation=tools/call tool={} outcome={} policyVersion={}",
                            auditUser(identity), auditApp(identity), tool, outcome, snapshot.version());
                }
            }
            return message;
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
