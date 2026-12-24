package demo.mercury.permission;

import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyFactory;
import java.security.interfaces.RSAPrivateKey;
import java.security.interfaces.RSAPublicKey;
import java.security.spec.PKCS8EncodedKeySpec;
import java.security.spec.X509EncodedKeySpec;
import java.time.Instant;
import java.util.Base64;
import java.util.Map;
import java.util.Set;

import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.nimbusds.jose.*;
import com.nimbusds.jose.crypto.RSASSASigner;
import com.nimbusds.jose.crypto.RSASSAVerifier;

/** Demo JWT profile. Key selection is always local, never from caller-controlled headers. */
public final class GatewayToken {
    public static final String FIELD = "mercury/identity";
    private static final JOSEObjectType TYPE = new JOSEObjectType("mercury-call+jwt");
    private static final ObjectMapper JSON = new ObjectMapper()
            .enable(DeserializationFeature.FAIL_ON_READING_DUP_TREE_KEY)
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
    private static final long TTL = 30;

    public record Verified(String serviceId, McpIdentity identity, String traceId, String requestId,
                           long policyVersion, ToolAsset asset, long issuedAt, long expiresAt) {}

    public static RSAPrivateKey privateKey(Path pem) throws Exception {
        var key = (RSAPrivateKey) KeyFactory.getInstance("RSA").generatePrivate(
                new PKCS8EncodedKeySpec(der(pem, "PRIVATE KEY")));
        if (key.getModulus().bitLength() < 2048) throw new IllegalArgumentException("INVALID_KEY_SIZE");
        return key;
    }

    public static RSAPublicKey publicKey(Path pem) throws Exception {
        var key = (RSAPublicKey) KeyFactory.getInstance("RSA").generatePublic(
                new X509EncodedKeySpec(der(pem, "PUBLIC KEY")));
        if (key.getModulus().bitLength() < 2048) throw new IllegalArgumentException("INVALID_KEY_SIZE");
        return key;
    }

    private static byte[] der(Path pem, String type) throws Exception {
        String text = Files.readString(pem).strip();
        String begin = "-----BEGIN " + type + "-----", end = "-----END " + type + "-----";
        if (!text.startsWith(begin) || !text.endsWith(end)) throw new IllegalArgumentException("INVALID_KEY_FORMAT");
        return Base64.getDecoder().decode(text.substring(begin.length(), text.length() - end.length()).replaceAll("\\s", ""));
    }

    public static String issue(RSAPrivateKey key, String issuer, McpIdentity identity, ToolAsset target,
                               String traceId, String requestId, long policyVersion, Instant now) throws Exception {
        var claims = JSON.createObjectNode().put("iss", issuer).put("aud", target.serverId())
                .put("iat", now.getEpochSecond()).put("exp", now.getEpochSecond() + TTL)
                .put("traceId", traceId).put("requestId", requestId).put("policyVersion", policyVersion)
                .put("environment", target.environment()).put("namespace", target.namespace())
                .put("serverId", target.serverId()).put("toolName", target.originalToolName())
                .put("applicationId", identity.application()).put("kind", identity.userId() == null ? "APPLICATION" : "USER");
        if (identity.userId() != null) {
            claims.put("userId", identity.userId()).put("departmentId", identity.department());
            claims.set("roles", JSON.valueToTree(identity.roles()));
        }
        var token = new JWSObject(new JWSHeader.Builder(JWSAlgorithm.RS256).type(TYPE).build(),
                new Payload(JSON.writeValueAsBytes(claims)));
        token.sign(new RSASSASigner(key));
        return token.serialize();
    }

    public static Verified verify(RSAPublicKey key, String issuer, ToolAsset target, Map<String, Object> meta,
                                  Instant now) throws Exception {
        if (meta == null || !(meta.get(FIELD) instanceof String encoded) || encoded.length() > 8192) return null;
        var jwt = JWSObject.parse(encoded);
        var header = jwt.getHeader();
        if (!JWSAlgorithm.RS256.equals(header.getAlgorithm()) || !TYPE.equals(header.getType())
                || !header.getIncludedParams().equals(Set.of("alg", "typ"))
                || !jwt.verify(new RSASSAVerifier(key))) return null;
        var c = (ObjectNode) JSON.readTree(jwt.getPayload().toBytes());
        long issued = number(c, "iat"), expires = number(c, "exp"), version = number(c, "policyVersion");
        if (issued > now.getEpochSecond() || expires <= now.getEpochSecond() || expires - issued > TTL
                || !issuer.equals(id(c, "iss")) || !target.serverId().equals(id(c, "aud"))
                || !target.equals(new ToolAsset(id(c, "environment"), id(c, "namespace"),
                        id(c, "serverId"), id(c, "toolName")))) return null;
        String application = id(c, "applicationId");
        McpIdentity identity;
        if ("APPLICATION".equals(id(c, "kind")) && !c.has("userId") && !c.has("departmentId") && !c.has("roles")) {
            identity = McpIdentity.applicationOnly(application);
        } else if ("USER".equals(id(c, "kind")) && c.path("roles").isArray()) {
            var roles = new java.util.HashSet<String>();
            for (var role : c.path("roles")) if (!role.isTextual() || !roles.add(role.textValue())) return null;
            identity = new McpIdentity(id(c, "userId"), id(c, "departmentId"), roles, application);
        } else return null;
        return new Verified(issuer, identity, id(c, "traceId"), id(c, "requestId"), version, target, issued, expires);
    }

    private static String id(ObjectNode c, String name) {
        String value = c.path(name).textValue();
        PermissionConfig.name(value);
        if (value.length() > 128) throw new IllegalArgumentException("INVALID_ID");
        return value;
    }

    private static long number(ObjectNode c, String name) {
        var value = c.path(name);
        if (!value.isIntegralNumber() || !value.canConvertToLong() || value.longValue() <= 0) {
            throw new IllegalArgumentException("INVALID_NUMBER");
        }
        return value.longValue();
    }

    private GatewayToken() {}
}
