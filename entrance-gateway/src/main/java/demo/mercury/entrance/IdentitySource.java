package demo.mercury.entrance;

import demo.mercury.permission.McpIdentity;

@FunctionalInterface
public interface IdentitySource {
    McpIdentity authenticate(String bearer);
}
