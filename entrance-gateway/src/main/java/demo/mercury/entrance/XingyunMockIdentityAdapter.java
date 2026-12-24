package demo.mercury.entrance;

import java.util.Map;
import java.util.Set;

import demo.mercury.permission.McpIdentity;

/** 固定演示令牌在可信入口解析，两个配置模式共用同一身份。 */
final class XingyunMockIdentityAdapter {
    private static final String APPLICATION = "mercury-demo";
    private static final Map<String, McpIdentity> IDENTITIES = Map.of(
            "application-token", McpIdentity.applicationOnly("mercury-job"),
            "research-token", new McpIdentity("research", "research", Set.of(), APPLICATION),
            "customer-token", new McpIdentity("customer", "customer", Set.of(), APPLICATION),
            "admin-token", new McpIdentity("admin", "administration", Set.of("mcp-admin"), APPLICATION));

    private XingyunMockIdentityAdapter() {
    }

    static McpIdentity authenticate(String token) {
        return IDENTITIES.get(token);
    }
}
