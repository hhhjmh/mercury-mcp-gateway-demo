package demo.mercury.permission;

import java.util.Objects;

public record ToolPermissionConfig(String name, boolean exposure, ToolPermission permission) {
    public ToolPermissionConfig {
        PermissionConfig.toolComponent(name);
        Objects.requireNonNull(permission, "MISSING_PERMISSION");
    }
}
