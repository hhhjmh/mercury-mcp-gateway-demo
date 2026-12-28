package example.orders;

import org.springframework.ai.tool.annotation.Tool;
import org.springframework.stereotype.Service;

@Service
public class ParcelTools {
    public record Quote(String parcelId, String source, int cents) {}

    @Tool(description = "Quote a synthetic parcel.")
    public Quote quoteParcel(String parcelId) {
        return new Quote(parcelId, "parcel-java", 625);
    }
}
