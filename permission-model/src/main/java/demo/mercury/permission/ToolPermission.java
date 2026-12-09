package demo.mercury.permission;

import java.util.List;

public record ToolPermission(List<String> applications, List<String> departments,
                             List<String> roles, List<String> users) {
    public ToolPermission {
        applications = PermissionConfig.selectors(applications).stream().sorted().toList();
        departments = PermissionConfig.selectors(departments).stream().sorted().toList();
        roles = PermissionConfig.selectors(roles).stream().sorted().toList();
        users = PermissionConfig.selectors(users).stream().sorted().toList();
    }
}
