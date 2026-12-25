package demo.mercury.gateway;

import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeoutException;

import com.fasterxml.jackson.databind.ObjectMapper;
import demo.mercury.permission.CallAudit.Outcome;
import io.modelcontextprotocol.spec.McpSchema.*;

/** M5-A. Run only in M7. */
public final class ForwardingChecks {
    public static void main(String[] args) throws Exception {
        var plain = new TextContent("Error: valid string");
        var image = new ImageContent(null, "AQID", "image/png", Map.of("credential", "private"));
        var raw = new CallToolResult(List.of(plain, image), false, null, Map.of("traceId", "t", "private", "x", "mercury/executed", true));
        var out = GatewayResults.forward(raw, null);
        check(GatewayResults.outcome(out) == Outcome.SUCCESS && plain.equals(out.content().get(0)));
        check(out.content().get(1) instanceof ImageContent i && (i.meta() == null || i.meta().isEmpty()) && i.data().equals("AQID"));
        check(out.meta().equals(Map.of("traceId", "t")));
        var visible = Map.<String, Object>of("traceId", "trace", "requestId", "child", "parentRequestId", "parent");
        for (boolean executed : List.of(true, false)) {
            var internal = new java.util.HashMap<>(visible);
            internal.put("mercury/executed", executed);
            internal.put("private", "fixture");
            var response = GatewayResults.forward(new CallToolResult(List.of(plain), !executed, null, internal), null);
            check(response.meta().equals(visible) && response.isError() == !executed);
        }
        for (var code : Outcome.values()) {
            if (code == Outcome.SUCCESS) continue;
            var failed = GatewayResults.failure(code, "t", "r");
            var forwarded = GatewayResults.forward(failed, Map.of("type", "object"));
            check(forwarded.equals(failed) && forwarded.isError() && GatewayResults.outcome(forwarded) == code);
        }
        Map<String, Object> schema = Map.of("type", "object", "required", List.of("source"));
        var data = Map.of("source", "demo");
        var mapper = new ObjectMapper();
        for (String bad : List.of("[]", "{\"type\":\"array\"}", "{\"type\":\"object\",\"required\":1}",
                "{\"type\":\"object\",\"$ref\":\"https://invalid.example/schema\"}")) {
            try {
                GatewayResults.validateSchema(mapper.readTree(bad));
                throw new AssertionError("Invalid output schema accepted");
            } catch (IllegalArgumentException expected) {
                // A broken definition must not poison subsequent valid definitions.
            }
        }
        GatewayResults.validateSchema(mapper.valueToTree(schema));
        var structured = new CallToolResult(List.of(), false, data, Map.of("requestId", "r"));
        var result = GatewayResults.forward(structured, schema);
        check(data.equals(result.structuredContent()) && result.meta().equals(structured.meta()));
        check(((TextContent) result.content().get(0)).text().equals("{\"source\":\"demo\"}"));
        try {
            GatewayResults.forward(raw, schema);
            throw new AssertionError("Missing structured result");
        } catch (IllegalArgumentException expected) {
            check(DownstreamCalls.classify(expected, true) == Outcome.RESULT_UNKNOWN);
        }
        check(DownstreamCalls.classify(new RuntimeException(new TimeoutException()), true) == Outcome.TIMEOUT);
        check(DownstreamCalls.classify(new java.io.IOException(), true) == Outcome.RESULT_UNKNOWN);
        check(DownstreamCalls.classify(new java.io.IOException(), false) == Outcome.DOWNSTREAM_ERROR);
    }

    private static void check(boolean ok) {
        if (!ok) throw new AssertionError("M5 forwarding mismatch");
    }
}
