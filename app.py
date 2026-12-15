"""ChatGPT MCP app for a premaster staged by the server operator."""
from contextlib import asynccontextmanager
import os
import shutil
from pathlib import Path
import subprocess
import sys

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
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
    """Measure the staged stereo premaster or run the synthetic stereo demo."""
    configured = os.environ.get("DVA_PREMASTER")
    if not configured and os.getenv("VERCEL") == "1":
        return analyze_demo()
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


def analyze_demo() -> dict[str, str]:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        from imageio_ffmpeg import get_ffmpeg_exe

        ffmpeg = get_ffmpeg_exe()
    try:
        result = subprocess.run(
            [ffmpeg, "-nostdin", "-hide_banner", "-f", "lavfi", "-i",
             "sine=frequency=440:duration=5:sample_rate=48000",
             "-af", "pan=stereo|c0=c0|c1=c0,ebur128=peak=true", "-f", "null", "-"],
            capture_output=True, text=True, check=True, timeout=15,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        raise ValueError("The synthetic audio demo failed.") from None
    _, separator, summary = result.stderr.rpartition("Summary:")
    if not separator:
        raise ValueError("FFmpeg produced no loudness summary.")
    report = summary.split("[out#", 1)[0].strip()
    return {"report": f"Synthetic stereo demo (5-second tone)\n\n{report}"}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    async with mcp.session_manager.run():
        yield


app = FastAPI(lifespan=lifespan)


@app.get("/", response_class=HTMLResponse)
def studio() -> str:
    return (ROOT / "index.html").read_text(encoding="utf-8")


app.mount("/", mcp.streamable_http_app())


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=mcp.settings.host, port=mcp.settings.port)
