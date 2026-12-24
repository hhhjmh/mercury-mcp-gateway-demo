package demo.mercury.gateway;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.List;
import java.util.Set;

import demo.mercury.permission.McpIdentity;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.util.Assert;
import org.springframework.web.servlet.function.ServerRequest;

/** 仅接受入口覆盖写入的身份头，并校验内部共享密钥。 */
@Component
final class InternalIdentity {
    private final byte[] expected;

    InternalIdentity(@Value("${mercury.internal-key}") String key) {
        Assert.hasText(key, "MERCURY_INTERNAL_KEY must be set");
        expected = key.getBytes(StandardCharsets.UTF_8);
    }

    private boolean trusted(ServerRequest request) {
        var keys = request.headers().header("X-Mercury-Key");
        return keys.size() == 1 && MessageDigest.isEqual(expected, keys.get(0).getBytes(StandardCharsets.UTF_8));
    }

    String verified(ServerRequest request) {
        List<String> identities = request.headers().header(McpIdentity.USER_HEADER);
        if (!trusted(request) || identities.size() != 1 || !request.headers().header(McpIdentity.KIND_HEADER).isEmpty()
                || !PermissionPolicy.IDENTITIES.contains(identities.get(0))) {
            return null;
        }
        return identities.get(0);
    }

    /** MCP 请求必须带入口生成的完整主体，服务管理接口沿用原有身份校验。 */
    McpIdentity verifiedPrincipal(ServerRequest request) {
        if (!trusted(request)) return null;
        var users = request.headers().header(McpIdentity.USER_HEADER);
        String user = users.size() == 1 ? users.get(0) : null;
        List<String> departments = request.headers().header(McpIdentity.DEPARTMENT_HEADER);
        List<String> applications = request.headers().header(McpIdentity.APPLICATION_HEADER);
        List<String> roles = request.headers().header(McpIdentity.ROLES_HEADER);
        if (applications.size() != 1) return null;
        try {
            // 入口必须显式声明纯应用。缺失或残缺的用户头不能降级为应用权限。
            if (request.headers().header(McpIdentity.KIND_HEADER).equals(List.of("APPLICATION"))) {
                if (!trusted(request) || !request.headers().header(McpIdentity.USER_HEADER).isEmpty()
                        || !departments.isEmpty() || !roles.isEmpty()) return null;
                return McpIdentity.applicationOnly(applications.get(0));
            }
            if (!request.headers().header(McpIdentity.KIND_HEADER).isEmpty() || user == null || departments.size() != 1 || roles.size() > 1) return null;
            return new McpIdentity(user, departments.get(0),
                    roles.isEmpty() ? Set.of() : Set.of(roles.get(0).split(",", -1)), applications.get(0));
        } catch (IllegalArgumentException exception) {
            return null;
        }
    }
}
