package demo.mercury.gateway;

import java.util.HashMap;
import java.util.List;
import java.util.Map;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.networknt.schema.SchemaLocation;
import com.networknt.schema.SchemaRegistry;
import com.networknt.schema.SpecificationVersion;
import io.modelcontextprotocol.json.McpJsonMapper;
import io.modelcontextprotocol.json.schema.JsonSchemaValidator;
import io.modelcontextprotocol.spec.McpSchema.*;

final class GatewayResults {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final McpJsonMapper MCP = McpJsonMapper.getDefault();

    enum Outcome {
        SUCCESS, INVALID_ARGUMENT, UNAUTHENTICATED, ACCESS_DENIED, BUSINESS_ERROR,
        DOWNSTREAM_ERROR, TIMEOUT, RESULT_UNKNOWN, PROTOCOL_ERROR, INTERNAL_ERROR
    }

    static Tool definition(ToolCatalog.ToolRef ref, ToolCatalog.Snapshot state) {
        var input = new HashMap<>(state.definition().getInputSchema());
        input.keySet().retainAll(List.of("type", "properties", "required", "additionalProperties", "$defs", "definitions"));
        var builder = Tool.builder().name(ref.gatewayName()).description(state.definition().getDescription())
                .inputSchema(MCP.convertValue(input, JsonSchema.class));
        var context = state.meta() == null ? null : state.meta().getInvokeContext();
        if (context != null && context.containsKey("mercury.outputSchema")) {
            var output = state.outputSchema();
            validateSchema(output);
            builder.outputSchema(MCP.convertValue(output, new io.modelcontextprotocol.json.TypeRef<Map<String, Object>>() {}));
        }
        return builder.build();
    }

    static void validateSchema(JsonNode schema) {
        if (schema == null || !"object".equals(schema.path("type").asText())) {
            throw new IllegalArgumentException("INVALID_OUTPUT_SCHEMA");
        }
        localOnly(schema, 0);
        var version = SpecificationVersion.DRAFT_2020_12;
        var registry = SchemaRegistry.withDefaultDialect(version);
        if (!registry.getSchema(SchemaLocation.of(version.getDialectId())).validate(schema).isEmpty()) {
            throw new IllegalArgumentException("INVALID_OUTPUT_SCHEMA");
        }
        registry.getSchema(schema).initializeValidators();
    }

    private static void localOnly(JsonNode node, int depth) {
        if (depth > 64 || node.has("$id") || node.has("$dynamicRef") || node.has("$recursiveRef")
                || node.has("$ref") && !node.path("$ref").asText().startsWith("#/")
                || node.has("$schema") && !"https://json-schema.org/draft/2020-12/schema".equals(node.path("$schema").asText())) {
            throw new IllegalArgumentException("UNSUPPORTED_SCHEMA_REFERENCE");
        }
        node.forEach(child -> localOnly(child, depth + 1));
    }

    static CallToolResult forward(CallToolResult raw, Map<String, Object> output) throws Exception {
        if (raw == null || raw.content() == null) throw new IllegalArgumentException("MISSING_RESULT");
        boolean failed = Boolean.TRUE.equals(raw.isError());
        var data = raw.structuredContent();
        if (!failed && output != null && (!(data instanceof Map<?, ?>)
                || !JsonSchemaValidator.getDefault().validate(output, data).valid())) {
            throw new IllegalArgumentException("OUTPUT_MISMATCH");
        }
        var meta = new HashMap<String, Object>();
        if (raw.meta() != null) {
            for (String field : List.of("traceId", "requestId", "parentRequestId")) {
                if (raw.meta().get(field) instanceof String id && id.matches("[A-Za-z0-9_.-]{1,128}")) {
                    meta.put(field, id);
                }
            }
        }
        var tree = (ObjectNode) JSON.readTree(MCP.writeValueAsBytes(
                new CallToolResult(raw.content(), failed, null, meta)));
        stripMetadata(tree.path("content"));
        tree.set("_meta", JSON.valueToTree(meta));
        var clean = MCP.readValue(JSON.writeValueAsBytes(tree), CallToolResult.class);
        List<Content> blocks = clean.content();
        if (!failed && output != null && blocks.isEmpty()) blocks = List.of(new TextContent(MCP.writeValueAsString(data)));
        return new CallToolResult(blocks, failed, data, meta);
    }

    private static void stripMetadata(JsonNode node) {
        if (node instanceof ObjectNode object) object.remove("_meta");
        node.forEach(GatewayResults::stripMetadata);
    }

    static CallToolResult failure(Outcome code, String traceId, String requestId) {
        var text = JSON.createObjectNode().put("code", code.name()).put("traceId", traceId)
                .put("requestId", requestId).toString();
        return CallToolResult.builder().isError(true).addTextContent(text)
                .meta(Map.of("traceId", traceId, "requestId", requestId)).build();
    }

    static Outcome outcome(CallToolResult result) {
        if (result == null || result.content() == null) return Outcome.PROTOCOL_ERROR;
        if (!Boolean.TRUE.equals(result.isError())) return Outcome.SUCCESS;
        if (result.content().size() == 1 && result.content().get(0) instanceof TextContent text) {
            try {
                var code = Outcome.valueOf(JSON.readTree(text.text()).path("code").asText());
                if (code != Outcome.SUCCESS) return code;
            } catch (Exception ignored) {
                // An unrecognized error is still an explicit tool failure.
            }
        }
        return Outcome.BUSINESS_ERROR;
    }

    private GatewayResults() {}
}
