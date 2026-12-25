package demo.mercury.admin;

import java.util.Map;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.*;

@RestControllerAdvice
class AdminErrors {
    @ExceptionHandler(org.springframework.web.server.ResponseStatusException.class)
    org.springframework.http.ResponseEntity<Map<String, String>> status(
            org.springframework.web.server.ResponseStatusException error) {
        String reason = error.getReason();
        return org.springframework.http.ResponseEntity.status(error.getStatusCode()).body(Map.of("error",
                reason != null && reason.matches("[A-Z_]{1,64}") ? reason : "REQUEST_FAILED"));
    }

    @ExceptionHandler({IllegalArgumentException.class, org.springframework.http.converter.HttpMessageNotReadableException.class})
    @ResponseStatus(HttpStatus.UNPROCESSABLE_ENTITY)
    Map<String, String> invalid() {
        return Map.of("error", "INVALID_INPUT");
    }
}
