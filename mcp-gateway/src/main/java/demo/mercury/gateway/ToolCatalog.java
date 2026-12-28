package demo.mercury.gateway;

import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

import com.alibaba.cloud.ai.mcp.nacos.NacosMcpProperties;
import com.alibaba.cloud.ai.mcp.nacos.service.NacosMcpOperationService;
import com.alibaba.nacos.api.NacosFactory;
import com.alibaba.nacos.api.ai.model.mcp.McpServerDetailInfo;
import com.alibaba.nacos.api.ai.model.mcp.McpTool;
import com.alibaba.nacos.api.ai.model.mcp.McpToolMeta;
import com.alibaba.nacos.api.exception.NacosException;
import com.alibaba.nacos.api.naming.NamingService;
import com.alibaba.nacos.maintainer.client.ai.AiMaintainerFactory;
import com.alibaba.nacos.maintainer.client.ai.AiMaintainerService;
import com.fasterxml.jackson.databind.ObjectMapper;
import demo.mercury.permission.ToolAsset;
import jakarta.annotation.PreDestroy;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/** 按命名空间枚举 MCP 定义。只有通过校验且已装入 SDK 的完整名称才允许调用。 */
@Component
class ToolCatalog {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final Logger log = LoggerFactory.getLogger(ToolCatalog.class);
    private final NacosMcpOperationService nacos;
    private final String environment;
    private final String namespace;
    private final AiMaintainerService directory;
    private final NamingService naming;
    private volatile Map<String, ToolAsset> available = Map.of();

    @Autowired
    ToolCatalog(NacosMcpOperationService nacos, NacosMcpProperties properties,
            @Value("${mercury.mcp.environment:local}") String environment) throws NacosException {
        this(nacos, environment, properties.getNamespace(),
                AiMaintainerFactory.createAiMaintainerService(properties.getNacosProperties()),
                NacosFactory.createNamingService(properties.getNacosProperties()));
    }

    ToolCatalog(NacosMcpOperationService nacos, String environment, String namespace,
                AiMaintainerService directory, NamingService naming) {
        this.nacos = nacos;
        this.environment = environment;
        this.namespace = namespace;
        this.directory = directory;
        this.naming = naming;
    }

    @PreDestroy
    void close() throws NacosException {
        if (naming != null) naming.shutDown();
    }

    boolean allows(String name) {
        return name != null && available.containsKey(name);
    }

    Map<String, ToolAsset> available() {
        return available;
    }

    synchronized void allow(ToolRef tool, boolean allow) {
        if (available.containsKey(tool.gatewayName()) == allow) return;
        var next = new HashMap<>(available);
        if (allow) next.put(tool.gatewayName(), asset(tool));
        else next.remove(tool.gatewayName());
        available = Map.copyOf(next);
    }

    ToolAsset asset(ToolRef tool) {
        return new ToolAsset(environment, namespace, tool.server(), tool.name());
    }

    Map<ToolRef, Snapshot> discover() throws NacosException {
        var result = new LinkedHashMap<ToolRef, Snapshot>();
        var seen = new HashMap<String, String>();
        var conflicts = new HashSet<String>();
        for (int page = 1; ; page++) {
            var servers = directory.listMcpServer(namespace, null, page, 100);
            for (var entry : servers.getPageItems()) {
                String name = entry.getName();
                if (!valid(name)) {
                    log.warn("Rejected ambiguous or invalid server name");
                    continue;
                }
                if (seen.containsKey(name)) {
                    if (!java.util.Objects.equals(seen.get(name), entry.getId())) {
                        log.warn("Rejected conflicting server name={}", name);
                        conflicts.add(name);
                    }
                    continue;
                }
                seen.put(name, entry.getId());
                try {
                    result.putAll(readServer(name));
                } catch (NacosException | RuntimeException e) {
                    log.warn("Failed to refresh server={} error={}", name, e.getClass().getSimpleName());
                }
            }
            if (page >= servers.getPagesAvailable()) break;
        }
        result.keySet().removeIf(tool -> conflicts.contains(tool.server()));
        return result;
    }

    private Map<ToolRef, Snapshot> readServer(String name) throws NacosException {
        var server = nacos.getServerDetail(name);
        if (!name.equals(server.getName()) || !namespace.equals(server.getNamespaceId())
                || !Set.of("mcp-streamable", "mcp-sse").contains(server.getProtocol())
                || server.getRemoteServerConfig() == null) {
            throw new IllegalStateException("Unsupported MCP server or namespace mismatch");
        }
        var ref = server.getRemoteServerConfig().getServiceRef();
        if (ref == null || !namespace.equals(ref.getNamespaceId())) {
            throw new IllegalStateException("Invalid service reference namespace");
        }
        var instances = naming.getAllInstances(ref.getServiceName(), ref.getGroupName(), false).stream()
                .map(i -> new Endpoint(i.getIp(), i.getPort(), i.isEnabled() && i.isHealthy() && i.getWeight() > 0))
                .toList();
        return index(server, instances);
    }

    // Use the same non-subscribed view as discovery. After a registry restart a
    // cached subscription can still be empty when live discovery reports ready.
    com.alibaba.nacos.api.naming.pojo.Instance select(Snapshot registered) throws NacosException {
        var ref = registered.server().getRemoteServerConfig().getServiceRef();
        if (!namespace.equals(ref.getNamespaceId())) throw new IllegalStateException("WRONG_SCOPE");
        return naming.selectOneHealthyInstance(ref.getServiceName(), ref.getGroupName(), false);
    }

    Snapshot live(ToolAsset asset, Snapshot registered) throws NacosException {
        if (!environment.equals(asset.environment()) || !namespace.equals(asset.namespace())) {
            throw new IllegalStateException("WRONG_SCOPE");
        }
        var ref = new ToolRef(asset.serverId(), asset.originalToolName());
        var latest = readServer(ref.server()).get(ref);
        return confirmed(registered, latest);
    }

    static Snapshot confirmed(Snapshot registered, Snapshot latest) {
        // Revision includes service binding, definition, transport and eligible local ports.
        if (latest == null || !latest.routable() || !registered.revision().equals(latest.revision())) {
            throw new IllegalStateException("ROUTE_CHANGED");
        }
        return latest;
    }

    static int choose(Snapshot current, String address, int port) {
        if (!current.routable()) throw new IllegalStateException("NO_TRUSTED_ENDPOINT");
        var preferred = new Endpoint(address, port, true);
        if (preferred.eligible()) {
            if (current.instances().contains(preferred)) return port;
            throw new IllegalStateException("STALE_ENDPOINT");
        }
        // Mixed service: only use a local member of this fresh, non-subscribed Naming response.
        var eligible = current.instances().stream().filter(Endpoint::eligible).toList();
        return eligible.get(java.util.concurrent.ThreadLocalRandom.current().nextInt(eligible.size())).port();
    }

    static boolean valid(String name) {
        return name != null && name.matches("[A-Za-z0-9_.-]+") && !name.contains("_tools_");
    }

    static Map<ToolRef, Snapshot> index(McpServerDetailInfo server, List<Endpoint> instances) {
        var result = new LinkedHashMap<ToolRef, Snapshot>();
        var spec = server.getToolSpec();
        if (spec == null || spec.getTools() == null) return result;
        var names = new HashSet<String>();
        for (var item : spec.getTools()) {
            String name = item.getName();
            var tool = new ToolRef(server.getName(), name);
            // 保持旧名称规则，拒绝分隔符重叠导致的歧义。
            if (!valid(name) || !tool.unambiguous() || !names.add(name) || item.getInputSchema() == null) {
                result.remove(tool);
                log.warn("Rejected conflicting or invalid tool name");
                continue;
            }
            var meta = spec.getToolsMeta() == null ? null : spec.getToolsMeta().get(name);
            var content = JSON.valueToTree(java.util.Arrays.asList(server.getProtocol(),
                    server.getRemoteServerConfig(), item, meta, server.getVersionDetail(),
                    instances.stream().filter(Endpoint::eligible).map(Endpoint::port).sorted().distinct().toList()));
            var revision = org.springframework.util.DigestUtils.md5DigestAsHex(
                    content.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8));
            result.put(tool, new Snapshot(server, item, meta, instances, revision));
        }
        return result;
    }

    record ToolRef(String server, String name) {
        boolean unambiguous() {
            String full = gatewayName();
            return full.indexOf("_tools_") == server.length() && full.lastIndexOf("_tools_") == server.length();
        }

        String gatewayName() {
            return server + "_tools_" + name;
        }
    }

    record Endpoint(String ip, int port, boolean healthy) {
        boolean eligible() {
            return healthy && "127.0.0.1".equals(ip) && port > 0 && port <= 65535;
        }
    }

    record Snapshot(McpServerDetailInfo server, McpTool definition, McpToolMeta meta,
                    List<Endpoint> instances, String revision) {
        boolean healthy() {
            return instances.stream().anyMatch(Endpoint::healthy);
        }

        boolean routable() {
            return server.isEnabled() && instances.stream().anyMatch(Endpoint::eligible);
        }

        com.fasterxml.jackson.databind.JsonNode outputSchema() {
            var context = meta == null ? null : meta.getInvokeContext();
            if (context == null || context.get("mercury.outputSchema") == null) return null;
            try {
                return JSON.reader().with(com.fasterxml.jackson.databind.DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
                        .with(com.fasterxml.jackson.databind.DeserializationFeature.FAIL_ON_READING_DUP_TREE_KEY)
                        .readTree(context.get("mercury.outputSchema"));
            } catch (com.fasterxml.jackson.core.JsonProcessingException e) {
                return null;
            }
        }
    }
}
