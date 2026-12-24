package demo.mercury.admin;

import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

public record AdminActor(String id, String department, Role role) {
    public enum Role { PLATFORM, EDITOR, REVIEWER, READER }

    public boolean platform() { return role == Role.PLATFORM; }
    public boolean sees(String scope) { return platform() || department.equals(scope); }

    void require(Role required) {
        if (!platform() && role != required) throw denied();
    }

    void check(String scope) {
        if (!sees(scope)) throw denied();
    }

    static ResponseStatusException denied() {
        return new ResponseStatusException(HttpStatus.FORBIDDEN, "SCOPE_OR_ROLE_DENIED");
    }
}
