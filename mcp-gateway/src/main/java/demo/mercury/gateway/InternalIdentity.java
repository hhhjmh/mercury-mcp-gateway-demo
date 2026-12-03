package demo.mercury.gateway;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.List;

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

    String verified(ServerRequest request) {
        List<String> keys = request.headers().header("X-Mercury-Key");
        List<String> identities = request.headers().header("X-Mercury-Identity");
        if (keys.size() != 1 || identities.size() != 1
                || !MessageDigest.isEqual(expected, keys.get(0).getBytes(StandardCharsets.UTF_8))
                || !PermissionTransport.isKnown(identities.get(0))) {
            return null;
        }
        return identities.get(0);
    }
}
