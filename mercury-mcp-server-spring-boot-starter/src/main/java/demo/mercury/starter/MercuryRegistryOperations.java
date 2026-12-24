package demo.mercury.starter;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Properties;

import com.alibaba.cloud.ai.mcp.nacos.service.NacosMcpOperationService;
import com.alibaba.nacos.api.ai.model.mcp.McpEndpointSpec;
import com.alibaba.nacos.api.ai.model.mcp.McpServerBasicInfo;
import com.alibaba.nacos.api.ai.model.mcp.McpToolMeta;
import com.alibaba.nacos.api.ai.model.mcp.McpToolSpecification;
import com.alibaba.nacos.api.exception.NacosException;
import com.alibaba.nacos.api.naming.NamingService;
import com.alibaba.nacos.api.naming.pojo.Instance;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.modelcontextprotocol.server.McpServerFeatures.SyncToolSpecification;
import org.springframework.ai.mcp.server.common.autoconfigure.properties.McpServerProperties;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.util.ReflectionUtils;

/** 由官方 Registry 驱动，沿用其元数据兼容检查、订阅、选址及唯一的 NamingService。 */
final class MercuryRegistryOperations extends NacosMcpOperationService implements ApplicationRunner, AutoCloseable {
    private static final String OUTPUT = "mercury.outputSchema";
    private static final ObjectMapper JSON = new ObjectMapper();
    private final NamingService naming;
    private final McpServerProperties server;
    private final List<SyncToolSpecification> tools;
    private Endpoint registered;

    MercuryRegistryOperations(Properties properties, McpServerProperties server,
            List<SyncToolSpecification> tools) throws NacosException {
        super(properties);
        this.server = server;
        this.tools = tools;
        // Alibaba 1.1.2.3 没有注销 API 或 getter。隔离此版本依赖，不另建客户端。
        var field = ReflectionUtils.findField(NacosMcpOperationService.class, "namingService", NamingService.class);
        if (field == null) throw new IllegalStateException("Unsupported Alibaba registry client");
        ReflectionUtils.makeAccessible(field);
        naming = (NamingService) ReflectionUtils.getField(field, this);
    }

    @Override
    public String createMcpServer(String name, McpServerBasicInfo info, McpToolSpecification spec,
            McpEndpointSpec endpoint) throws NacosException {
        appendSchemas(spec, tools);
        return super.createMcpServer(name, info, spec, endpoint);
    }

    @Override
    public boolean updateMcpServer(String name, McpServerBasicInfo info, McpToolSpecification spec,
            McpEndpointSpec endpoint) throws NacosException {
        appendSchemas(spec, tools);
        return super.updateMcpServer(name, info, spec, endpoint);
    }

    static void appendSchemas(McpToolSpecification spec, List<SyncToolSpecification> tools) {
        if (spec.getToolsMeta() == null) spec.setToolsMeta(new HashMap<>());
        for (var item : tools) {
            var tool = item.tool();
            if (tool.outputSchema() == null) continue;
            var meta = spec.getToolsMeta().computeIfAbsent(tool.name(), key -> new McpToolMeta());
            var context = meta.getInvokeContext() == null ? new HashMap<String, String>()
                    : new HashMap<>(meta.getInvokeContext());
            context.put(OUTPUT, JSON.valueToTree(tool.outputSchema()).toString());
            meta.setInvokeContext(context);
        }
    }

    // 不允许同版本多个实例声明不同的输出结构，也不覆写已有同版本声明。
    private void verifyOutputs() throws NacosException {
        var detail = getServerDetail(server.getName(), server.getVersion());
        var meta = detail.getToolSpec().getToolsMeta();
        for (var item : tools) {
            var tool = item.tool();
            var entry = meta == null ? null : meta.get(tool.name());
            String schema = entry == null || entry.getInvokeContext() == null ? null : entry.getInvokeContext().get(OUTPUT);
            try {
                if (schema == null ? tool.outputSchema() == null :
                        JSON.readTree(schema).equals(JSON.valueToTree(tool.outputSchema()))) continue;
            } catch (JsonProcessingException invalid) {
                throw new IllegalStateException("Invalid output schema for " + tool.name());
            }
            throw new IllegalStateException("Output schema mismatch for " + tool.name() + ", change server version");
        }
    }

    @Override
    public synchronized void registerService(String name, String group, Instance instance) throws NacosException {
        if (registered != null) return;
        verifyOutputs();
        super.registerService(name, group, instance);
        registered = new Endpoint(name, group, instance);
    }

    @Override
    public synchronized void run(ApplicationArguments args) {
        // 官方监听器会记录并吞掉部分注册异常，不允许未登记的进程报告就绪。
        if (registered == null) throw new IllegalStateException("MCP registration failed. Check Nacos and schema compatibility");
    }

    @Override
    public synchronized void close() throws NacosException {
        try {
            if (registered != null) {
                naming.deregisterInstance(registered.name(), registered.group(), registered.instance());
                registered = null;
            }
        } finally {
            try {
                naming.shutDown();
            } finally {
                getConfigService().shutDown();
            }
        }
    }

    private record Endpoint(String name, String group, Instance instance) {}
}
