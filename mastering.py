"""DVA Mastering foundation, using FFmpeg and FFplay."""
import argparse
import json
from pathlib import Path
import subprocess


def run(*args, capture=False):
    return subprocess.run(args, check=True, capture_output=capture, text=capture)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["analyze", "play", "waveform", "export"])
    parser.add_argument("source", type=Path)
    parser.add_argument("output", nargs="?", type=Path)
    args = parser.parse_args()
    source = str(args.source.resolve())
    probe = run("ffprobe", "-v", "error", "-select_streams", "a:0",
                "-show_streams", "-of", "json", source, capture=True)
    streams = json.loads(probe.stdout)["streams"]
    if not streams or streams[0]["channels"] != 2:
        parser.error("Select a file whose first audio stream is stereo.")
    if args.action == "play":
        run("ffplay", "-autoexit", "-showmode", "1", source)
        return
    ffmpeg = ["ffmpeg", "-nostdin", "-hide_banner", "-i", source, "-map", "0:a:0"]
    if args.action == "analyze":
        report = run(*ffmpeg, "-af", "ebur128=peak=true", "-f", "null", "-", capture=True)
        print(report.stderr.rsplit("Summary:", 1)[-1].strip())
        return
    if not args.output or args.source.resolve() == args.output.resolve():
        parser.error("Supply a separate output path.")
    output = str(args.output.resolve())
    if args.action == "waveform":
        if args.output.suffix.lower() != ".png":
            parser.error("The waveform output must be a PNG.")
        run(*ffmpeg[:-2], "-n", "-filter_complex", "[0:a:0]showwavespic=s=1400x320:split_channels=1[wave]", "-map", "[wave]",
            "-frames:v", "1", "-update", "1", output)
        return
    codec = {".wav": "pcm_f32le", ".flac": "flac"}.get(args.output.suffix.lower())
    if not codec:
        parser.error("Export supports WAV or FLAC.")
    options = ["-sample_fmt", "s32", "-bits_per_raw_sample", "24"] if codec == "flac" else []
    run(*ffmpeg, "-n", "-map_metadata", "-1", "-c:a", codec, *options, output)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.stderr or str(error)) from None
    except FileNotFoundError as error:
        raise SystemExit(f"Required executable missing: {error.filename}") from None
