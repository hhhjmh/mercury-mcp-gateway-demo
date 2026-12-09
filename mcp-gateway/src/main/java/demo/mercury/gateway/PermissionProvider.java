package demo.mercury.gateway;

import demo.mercury.permission.PermissionConfig;

public interface PermissionProvider {
    PermissionConfig load();
}
