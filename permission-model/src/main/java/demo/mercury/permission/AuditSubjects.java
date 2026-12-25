package demo.mercury.permission;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/** Domain-separated pseudonyms. Preserve the M6 user/application encoding across upgrades. */
public final class AuditSubjects {
    private final SecretKeySpec key;
    private final String keyId;

    public AuditSubjects(String file) {
        SecretKeySpec secret = null;
        try {
            if (!file.isBlank() && Files.size(Path.of(file)) <= 128) {
                byte[] bytes = Base64.getDecoder().decode(Files.readString(Path.of(file)).strip());
                if (bytes.length == 32) secret = new SecretKeySpec(bytes, "HmacSHA256");
                Arrays.fill(bytes, (byte) 0);
            }
        } catch (Exception ignored) {
            // Never log the path, secret or parser exception.
        }
        key = secret;
        keyId = sign("mercury/audit/key-id/v1");

    }

    private String sign(String input) {
        if (key == null) return null;
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(key);
            return HexFormat.of().formatHex(mac.doFinal(input.getBytes(StandardCharsets.UTF_8)), 0, 16);
        } catch (java.security.GeneralSecurityException ignored) {
            return null;
        }
    }

    public String subject(McpIdentity identity) {
        if (identity == null) return null;
        return sign("v1/" + (identity.userId() == null ? "app/" : "user/") + identity.application()
                + "/" + Objects.toString(identity.userId(), ""));
    }

    public String keyId() { return keyId; }

    public String subject(Grant grant) {
        String app = grant.application();
        return switch (grant.subjectType()) {
            case USER -> sign("v1/user/" + app + "/" + grant.subjectId());
            case APPLICATION -> sign("v1/app/" + app + "/");
            case ROLE, DEPARTMENT -> sign("v1/" + grant.subjectType() + "/" + app + "/" + grant.subjectId());
        };
    }
}
