package demo.mercury.gateway;

import java.util.Map;
import java.util.Set;

import demo.mercury.permission.McpIdentity;

/** 固定演示令牌在可信入口解析，两个配置模式共用同一身份。 */
@org.springframework.stereotype.Component
final class DemoIdentitySource implements IdentitySource {
    private static final Map<String, McpIdentity> IDENTITIES = Map.of(
            "order-user-token", new McpIdentity("buyer", "orders", Set.of("reader"), "order-demo"),
            "order-peer-token", new McpIdentity("peer", "support", Set.of("reviewer"), "order-demo"),
            "order-other-token", new McpIdentity("buyer", "orders", Set.of("reader"), "other-demo"),
            "order-app-token", McpIdentity.applicationOnly("order-demo"),
            "order-ungranted-token", McpIdentity.applicationOnly("other-demo"));

    @Override
    public McpIdentity authenticate(String token) {
        return IDENTITIES.get(token);
    }
}
