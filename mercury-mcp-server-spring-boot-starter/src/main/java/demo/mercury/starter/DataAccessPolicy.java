package demo.mercury.starter;

import com.fasterxml.jackson.databind.JsonNode;

/** 参数已通过 Schema 校验。按业务对象校验数据范围，缺省拒绝。 */
@FunctionalInterface
public interface DataAccessPolicy {
    boolean allows(InvocationContext context, JsonNode arguments);
}
