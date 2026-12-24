package demo.mercury.gateway;

import demo.mercury.permission.PermissionConfig;

public interface PermissionProvider {
    PermissionConfig load();
    default String validator() { return null; }
}
