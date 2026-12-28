package demo.mercury.gateway;

import java.io.IOException;
import java.io.InputStream;
import java.nio.file.Files;
import java.nio.file.Path;

import demo.mercury.permission.PermissionConfig;
import demo.mercury.permission.PermissionConfigDocument;
import org.springframework.core.io.ClassPathResource;
import org.yaml.snakeyaml.DumperOptions;
import org.yaml.snakeyaml.LoaderOptions;
import org.yaml.snakeyaml.representer.Representer;
import org.yaml.snakeyaml.Yaml;
import org.yaml.snakeyaml.constructor.SafeConstructor;
import org.yaml.snakeyaml.error.YAMLException;

/** 将严格校验的 YAML 映射为共享模型。 */
final class LocalPermissionProvider implements PermissionProvider {
    private static final int MAX_BYTES = PermissionConfigDocument.MAX_BYTES;
    private final Path file;
    private PermissionConfig cached;
    private byte[] lastBytes;

    LocalPermissionProvider(String externalFile) {
        file = externalFile.isBlank() ? null : Path.of(externalFile).toAbsolutePath();
    }

    @Override
    public synchronized PermissionConfig load() {
        if (file == null && cached != null) return cached;
        try (InputStream input = file == null ? new ClassPathResource("mercury-permissions.yml").getInputStream()
                : Files.newInputStream(file)) {
            byte[] bytes = input.readNBytes(MAX_BYTES + 1);
            if (bytes.length > MAX_BYTES) {
                throw new IllegalArgumentException("POLICY_TOO_LARGE");
            }
            // Timestamp and size alone cannot confirm source health or same-size replacements.
            boolean same = java.util.Arrays.equals(bytes, lastBytes);
            if (same) {
                return cached;
            }
            var options = new LoaderOptions();
            options.setAllowDuplicateKeys(false);
            options.setMaxAliasesForCollections(0);
            var output = new DumperOptions();
            var yaml = new Yaml(new SafeConstructor(options), new Representer(output), output, options);
            var root = yaml.load(new java.io.ByteArrayInputStream(bytes));
            cached = PermissionConfigDocument.parse(root);
            lastBytes = bytes;
            return cached;
        } catch (IOException exception) {
            throw new IllegalArgumentException("SOURCE_UNAVAILABLE");
        } catch (YAMLException exception) {
            throw new IllegalArgumentException("INVALID_YAML");
        }
    }
}
