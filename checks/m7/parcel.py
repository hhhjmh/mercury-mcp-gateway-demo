"""Minimal independent, restricted parcel service."""
import os
import sys
from pathlib import Path
from mercury_mcp import MercuryMCP
from pydantic import BaseModel


def scope(context, args):
    return (
        context.application_id == "order-demo"
        and context.tool_name == "quoteParcel"
        and args.get("parcelId") == "PK-1"
    )


app = MercuryMCP(name="parcel-python", port=18102, data_access=scope,
                 gateway_public_key=Path(os.environ["MERCURY_GATEWAY_PUBLIC_KEY"]))


class Quote(BaseModel):
    parcelId: str
    source: str
    cents: int


@app.tool(description="Quote a synthetic parcel.")
def quoteParcel(parcelId: str) -> Quote:
    return Quote(parcelId=parcelId, source=app.config.name, cents=725)


if __name__ == "__main__":
    app.run(stop_file=Path(sys.argv[2]) if len(sys.argv) == 3 else None)
