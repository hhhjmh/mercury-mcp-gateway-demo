package demo.mercury.admin;

import demo.mercury.permission.ToolAsset;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

@Component
record AssetScope(@Value("${mercury.admin.environment}") String environment,
                  @Value("${mercury.admin.nacos-namespace}") String namespace) {
    ToolAsset asset(String server, String name) {
        return new ToolAsset(environment, namespace, server, name);
    }

    void check(ToolAsset asset) {
        if (!environment.equals(asset.environment()) || !namespace.equals(asset.namespace())) {
            throw new IllegalArgumentException("WRONG_TARGET");
        }
    }
}
