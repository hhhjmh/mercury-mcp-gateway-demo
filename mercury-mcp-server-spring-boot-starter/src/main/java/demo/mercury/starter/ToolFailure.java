package demo.mercury.starter;

/** 仅将固定类别返回给调用方，不透传业务消息。 */
public final class ToolFailure extends RuntimeException {
    public enum Code {
        INVALID_ARGUMENT, UNAUTHENTICATED, ACCESS_DENIED, BUSINESS_ERROR,
        DOWNSTREAM_ERROR, TIMEOUT, INTERNAL_ERROR
    }

    private final Code code;

    public ToolFailure(Code code) {
        super(code.name());
        this.code = code;
    }

    public Code code() {
        return code;
    }
}
