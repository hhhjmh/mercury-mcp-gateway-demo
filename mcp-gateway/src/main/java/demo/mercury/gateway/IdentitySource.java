package demo.mercury.gateway;

import demo.mercury.permission.McpIdentity;

@FunctionalInterface
public interface IdentitySource {
    McpIdentity authenticate(String bearer);
}
