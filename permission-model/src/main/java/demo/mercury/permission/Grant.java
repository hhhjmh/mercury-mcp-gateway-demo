package demo.mercury.permission;

import java.time.Instant;

/** 单条规则同时匹配应用和主体。有效区间为左闭右开，缺省端点表示无限制。 */
public record Grant(ToolAsset asset, String application, SubjectType subjectType, String subjectId,
                    Instant validFrom, Instant validUntil, boolean enabled) {
    public enum SubjectType { USER, DEPARTMENT, ROLE, APPLICATION }

    public Grant {
        if (asset == null || subjectType == null) throw new IllegalArgumentException("INVALID_GRANT");
        PermissionConfig.name(application);
        PermissionConfig.name(subjectId);
        if (subjectType == SubjectType.APPLICATION && !application.equals(subjectId)) {
            throw new IllegalArgumentException("INVALID_APPLICATION_SUBJECT");
        }
        if (validFrom != null && validUntil != null && !validFrom.isBefore(validUntil)) {
            throw new IllegalArgumentException("INVALID_GRANT_INTERVAL");
        }
    }

    public boolean matches(McpIdentity identity, Instant at) {
        if (!enabled || identity == null || !application.equals(identity.application())
                || validFrom != null && at.isBefore(validFrom)
                || validUntil != null && !at.isBefore(validUntil)) return false;
        if (identity.userId() == null) return subjectType == SubjectType.APPLICATION;
        return switch (subjectType) {
            case USER -> subjectId.equals(identity.userId());
            case DEPARTMENT -> subjectId.equals(identity.department());
            case ROLE -> identity.roles().contains(subjectId);
            case APPLICATION -> false;
        };
    }
}
