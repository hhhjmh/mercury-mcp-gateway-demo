package demo.mercury.permission;

import java.util.Set;

/** 已认证入口传递的主体，权限配置不会生成或覆盖这些属性。 */
public record McpIdentity(String userId, String department, Set<String> roles, String application) {
    public static final String TRACE_HEADER = "X-Mercury-Trace-Id";
    public static final String REQUEST_HEADER = "X-Mercury-Request-Id";
    public static final String KIND_HEADER = "X-Mercury-Principal-Kind";
    public static final String USER_HEADER = "X-Mercury-Identity";
    public static final String DEPARTMENT_HEADER = "X-Mercury-Department";
    public static final String ROLES_HEADER = "X-Mercury-Roles";
    public static final String APPLICATION_HEADER = "X-Mercury-Application";

    public static McpIdentity applicationOnly(String application) {
        return new McpIdentity(null, null, Set.of(), application);
    }

    public McpIdentity {
        if (userId == null) {
            if (department != null || !roles.isEmpty()) throw new IllegalArgumentException("INVALID_APP_IDENTITY");
        } else {
            PermissionConfig.name(userId);
            PermissionConfig.name(department);
        }
        PermissionConfig.name(application);
        roles = Set.copyOf(roles);
        roles.forEach(PermissionConfig::name);
    }
}
