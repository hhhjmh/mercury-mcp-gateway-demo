package demo.mercury.permission;

import java.util.HashSet;
import java.util.List;

public record ServerPermissionConfig(String namespace, String name, List<ToolPermissionConfig> tools) {
    public ServerPermissionConfig {
        PermissionConfig.name(namespace);
        PermissionConfig.toolComponent(name);
        tools = List.copyOf(tools);
        var names = new HashSet<String>();
        for (var tool : tools) {
            if (!names.add(tool.name())) {
                throw new IllegalArgumentException("DUPLICATE_TOOL");
            }
        }
    }
}
