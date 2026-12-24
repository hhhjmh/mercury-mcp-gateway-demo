package demo.mercury.permission;

/** 资产键跨环境、命名空间唯一，MCP 名称只在单个 Gateway 内使用。 */
public record ToolAsset(String environment, String namespace, String serverId, String originalToolName) {
    public ToolAsset {
        PermissionConfig.name(environment);
        PermissionConfig.name(namespace);
        PermissionConfig.toolComponent(serverId);
        PermissionConfig.toolComponent(originalToolName);
        String full = serverId + "_tools_" + originalToolName;
        if (full.indexOf("_tools_") != serverId.length() || full.lastIndexOf("_tools_") != serverId.length()) {
            throw new IllegalArgumentException("AMBIGUOUS_GATEWAY_NAME");
        }
    }

    public String gatewayName() {
        return serverId + "_tools_" + originalToolName;
    }
}
