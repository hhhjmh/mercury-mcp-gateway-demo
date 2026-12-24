package demo.mercury.admin;

/** Separate trust domain from the MCP caller identity source. */
@FunctionalInterface
public interface AdminIdentitySource {
    AdminActor authenticate(String authorization);
}
