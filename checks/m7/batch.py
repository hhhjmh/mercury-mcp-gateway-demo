import os
import sys
from pathlib import Path

from mercury_mcp import MercuryMCP, ToolFailure
from pydantic import BaseModel

app = MercuryMCP(
    name="b-python-lab", port=18102, gateway_public_key=Path(os.environ["MERCURY_GATEWAY_PUBLIC_KEY"])
)


class Batch(BaseModel):
    source: str
    code: str


@app.tool(public=True, description="Read a synthetic batch.")
def lookupBatch(code: str) -> Batch:
    if code == "business":
        raise ToolFailure()
    return Batch(source=app.config.name, code=code)


@app.tool(public=True, description="Fail during conversion")
def brokenOutput(code: str) -> Batch:
    return None


if __name__ == "__main__":
    assert sys.argv[1] == "--stop-file"
    app.run(stop_file=Path(sys.argv[2]))
