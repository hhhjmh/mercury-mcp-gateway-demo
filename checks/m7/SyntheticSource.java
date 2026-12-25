package demo.mercury.entrance;

import java.util.Set;
import demo.mercury.permission.McpIdentity;
import org.springframework.context.annotation.Primary;
import org.springframework.stereotype.Component;

/** Test classpath only. Exercise the real entrance with additional synthetic users. */
@Component
@Primary
final class SyntheticSource implements IdentitySource {
    private final XingyunMockIdentityAdapter mock;
    SyntheticSource(XingyunMockIdentityAdapter mock) { this.mock = mock; }

    @Override public McpIdentity authenticate(String token) {
        return switch (token) {
            case "multi-token" -> new McpIdentity("fixture", "support", Set.of("reader", "reviewer"), "order-demo");
            case "bpeer-token" -> new McpIdentity("peer", "support", Set.of("reviewer"), "other-demo");
            default -> mock.authenticate(token);
        };
    }
}
