"""ChatGPT MCP app for a premaster staged by the server operator."""
import os
from pathlib import Path
import subprocess
import sys

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

mcp = FastMCP("DVA Mastering", host="0.0.0.0",
              port=int(os.environ.get("PORT", "8000")), json_response=True,
              stateless_http=True)
VIEW = "ui://dva-mastering/report.html"
ROOT = Path(__file__).resolve().parent


@mcp.resource(VIEW, mime_type="text/html;profile=mcp-app")
def report_view() -> str:
    return (ROOT / "report.html").read_text(encoding="utf-8")


@mcp.tool(meta={"ui": {"resourceUri": VIEW}},
          annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
def analyze_premaster() -> dict[str, str]:
    """Measure the configured stereo premaster for loudness range and true peak."""
    configured = os.environ.get("DVA_PREMASTER")
    if not configured or not Path(configured).is_file():
        raise ValueError("No premaster is staged on the mastering server.")
    try:
        result = subprocess.run(
            [sys.executable, str(ROOT / "mastering.py"), "analyze", configured],
            capture_output=True, text=True, timeout=90, check=True,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        raise ValueError("Analysis failed. Check that the staged file is stereo and readable.") from None
    return {"report": result.stdout.split("[out#", 1)[0].strip()}


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
