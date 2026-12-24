package demo.mercury.gateway;

import java.time.Instant;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

import com.alibaba.cloud.ai.mcp.nacos.NacosMcpProperties;
import com.alibaba.cloud.ai.mcp.nacos.service.NacosMcpOperationService;
import com.alibaba.nacos.api.NacosFactory;
import com.alibaba.nacos.api.ai.model.mcp.McpEndpointSpec;
import com.alibaba.nacos.api.ai.model.mcp.McpServerDetailInfo;
import com.alibaba.nacos.api.ai.model.mcp.McpTool;
import com.alibaba.nacos.api.ai.model.mcp.McpToolMeta;
import com.alibaba.nacos.api.exception.NacosException;
import com.alibaba.nacos.api.naming.NamingService;
import com.alibaba.nacos.maintainer.client.ai.AiMaintainerFactory;
import com.alibaba.nacos.maintainer.client.ai.AiMaintainerService;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.annotation.PreDestroy;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/** 按命名空间枚举 MCP 定义。只有通过校验且已装入 SDK 的完整名称才允许调用。 */
@Component
class ToolCatalog {
    private static final String CHANGED_AT = "mercury.stateChangedAt";
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final Logger log = LoggerFactory.getLogger(ToolCatalog.class);
    private final NacosMcpOperationService nacos;
    private final String environment;
    private final String namespace;
    private final AiMaintainerService directory;
    private final NamingService naming;
    private volatile Set<String> available = Set.of();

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
        return name != null && available.contains(name);
    }

    Set<String> available() {
        return available;
    }

    synchronized void allow(ToolRef tool, boolean allow) {
        if (available.contains(tool.gatewayName()) == allow) return;
        var next = new HashSet<>(available);
        if (allow) next.add(tool.gatewayName());
        else next.remove(tool.gatewayName());
        available = Set.copyOf(next);
    }

    Asset asset(ToolRef tool) {
        return new Asset(environment, namespace, tool.server(), tool.name());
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
                    log.warn("Rejected ambiguous or invalid server name={}", name);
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

    Snapshot read(ToolRef tool) throws NacosException {
        var state = readServer(tool.server()).get(tool);
        if (state == null) throw new IllegalStateException("Unknown or conflicting tool");
        return state;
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
            // 官方回调按最后一个分隔符截取原名，边界重叠也会造成错路由。
            if (!valid(name) || !tool.unambiguous() || !names.add(name) || item.getInputSchema() == null) {
                result.remove(tool);
                log.warn("Rejected conflicting or invalid tool={}", tool.gatewayName());
                continue;
            }
            var meta = spec.getToolsMeta() == null ? null : spec.getToolsMeta().get(name);
            var content = JSON.valueToTree(java.util.Arrays.asList(server.getProtocol(),
                    server.getRemoteServerConfig(), item, meta, server.getVersionDetail()));
            var revision = org.springframework.util.DigestUtils.md5DigestAsHex(
                    content.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8));
            result.put(tool, new Snapshot(server, item, meta, instances, revision));
        }
        return result;
    }

    void write(ToolRef tool, Snapshot snapshot, boolean enabled) throws NacosException {
        var server = snapshot.server();
        var spec = server.getToolSpec();
        var metadata = spec.getToolsMeta() == null ? new HashMap<String, McpToolMeta>()
                : new HashMap<>(spec.getToolsMeta());
        var oldMeta = snapshot.meta();
        var newMeta = new McpToolMeta();
        var context = oldMeta == null || oldMeta.getInvokeContext() == null ? new HashMap<String, String>()
                : new HashMap<>(oldMeta.getInvokeContext());
        if (snapshot.enabled() != enabled) {
            context.put(CHANGED_AT, Instant.now().toString());
        }
        newMeta.setInvokeContext(context);
        newMeta.setTemplates(oldMeta == null ? null : oldMeta.getTemplates());
        newMeta.setEnabled(enabled);
        metadata.put(tool.name(), newMeta);
        spec.setToolsMeta(metadata);

        var serviceRef = server.getRemoteServerConfig().getServiceRef();
        var endpoint = new McpEndpointSpec();
        endpoint.setType("REF");
        endpoint.setData(new HashMap<>(Map.of(
                "namespaceId", serviceRef.getNamespaceId(),
                "groupName", serviceRef.getGroupName(),
                "serviceName", serviceRef.getServiceName())));
        if (!nacos.updateMcpServer(tool.server(), server, spec, endpoint)) {
            throw new IllegalStateException("Nacos did not confirm update");
        }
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

    record Asset(String environment, String namespace, String serverId, String originalToolName) {}
    record Endpoint(String ip, int port, boolean healthy) {}

    record Snapshot(McpServerDetailInfo server, McpTool definition, McpToolMeta meta,
                    List<Endpoint> instances, String revision) {
        boolean healthy() {
            return instances.stream().anyMatch(Endpoint::healthy);
        }

        boolean routable() {
            return server.isEnabled() && enabled() && healthy();
        }

        com.fasterxml.jackson.databind.JsonNode outputSchema() {
            var context = meta == null ? null : meta.getInvokeContext();
            if (context == null || !context.containsKey("mercury.outputSchema")) return null;
            try {
                return JSON.readTree(context.get("mercury.outputSchema"));
            } catch (com.fasterxml.jackson.core.JsonProcessingException e) {
                return null;
            }
        }

        boolean enabled() {
            return meta == null || meta.isEnabled();
        }

        String changedAt() {
            var context = meta == null ? null : meta.getInvokeContext();
            return context == null ? null : context.get(CHANGED_AT);
        }
    }
}
