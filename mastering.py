"""DVA Mastering foundation, using FFmpeg and FFplay."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory


def run(*args, capture=False):
    return subprocess.run(args, check=True, capture_output=capture, text=capture)


def stereo_stream(source):
    probe = run("ffprobe", "-v", "error", "-select_streams", "a:0",
                "-show_streams", "-of", "json", source, capture=True)
    streams = json.loads(probe.stdout)["streams"]
    if not streams or streams[0]["channels"] != 2:
        raise ValueError(f"{source.name}: select a file whose first audio stream is stereo.")
    return streams[0]


def ffmpeg_input(source):
    return ["ffmpeg", "-nostdin", "-hide_banner", "-i", str(source), "-map", "0:a:0"]


def measure(source):
    result = run(*ffmpeg_input(source), "-af", "ebur128=peak=true", "-f", "null", "-", capture=True)
    _, separator, summary = result.stderr.rpartition("Summary:")
    if not separator:
        raise ValueError("FFmpeg did not return a loudness summary.")
    return summary.split("[out#", 1)[0].strip()


def metric(report, label, unit):
    match = re.search(rf"^\s*{label}:\s*(-?(?:[0-9]+(?:\.[0-9]+)?|inf))\s+{unit}",
                      report, re.MULTILINE)
    if not match:
        raise ValueError(f"Unable to read {label} from the loudness report.")
    return float(match.group(1))


def compare(source, reference):
    stereo_stream(reference)
    source_report = measure(source)
    reference_report = measure(reference)
    source_lufs = metric(source_report, "I", "LUFS")
    reference_lufs = metric(reference_report, "I", "LUFS")
    print(f"Premaster · {source.name}\n{source_report}")
    print(f"\nReference · {reference.name}\n{reference_report}")
    # The FFmpeg EBU R128 summary uses -70 LUFS when the absolute gate rejects all blocks.
    if min(source_lufs, reference_lufs) <= -70:
        print("\nGain offset unavailable because a track is at or below the loudness gate.")
    else:
        print(f"\nPremaster gain to match reference: {reference_lufs - source_lufs:+.1f} dB")


def render_master(source, output, gain, eq, ceiling, sample_rate):
    filters = []
    if eq:
        freq, q, boost = eq
        if not (0 < freq < sample_rate / 2 and 0.1 <= q <= 20 and -24 <= boost <= 24):
            raise ValueError("EQ requires a frequency below Nyquist, Q from 0.1 to 20, and ±24 dB gain.")
        filters.append(f"equalizer=f={freq}:t=q:w={q}:g={boost}:r=f64")
    filters.append(f"volume={gain}dB:precision=double")
    with TemporaryDirectory(prefix=".dva-", dir=output.parent) as directory:
        staged = Path(directory) / "master.wav"
        run(*ffmpeg_input(source), "-loglevel", "error", "-af", ",".join(filters),
            "-map_metadata", "-1", "-c:a", "pcm_f32le", str(staged))
        report = measure(staged)
        peak = metric(report, "Peak", "dBFS")
        if peak > ceiling:
            raise ValueError(f"Rendered true peak is {peak:.1f} dBTP, above the {ceiling:.1f} dBTP ceiling.")
        os.link(staged, output)
    print(f"Saved {output}\n{report}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["analyze", "play", "waveform", "export", "compare", "master"])
    parser.add_argument("source", type=Path)
    parser.add_argument("output", nargs="?", type=Path)
    parser.add_argument("--gain-db", type=float, default=0.0)
    parser.add_argument("--eq", nargs=3, type=float, metavar=("HZ", "Q", "DB"))
    parser.add_argument("--ceiling-dbtp", type=float, default=-1.0)
    args = parser.parse_args()
    source_path = args.source.resolve()
    source = str(source_path)
    stream = stereo_stream(source_path)
    if args.action == "compare":
        if not args.output:
            parser.error("Supply a reference file after the premaster.")
        compare(source_path, args.output.resolve())
        return
    if args.action == "play":
        run("ffplay", "-autoexit", "-showmode", "1", source)
        return
    ffmpeg = ffmpeg_input(source)
    if args.action == "analyze":
        print(measure(source_path))
        return
    if not args.output or args.source.resolve() == args.output.resolve():
        parser.error("Supply a separate output path.")
    output = str(args.output.resolve())
    if args.action == "master":
        if args.output.suffix.lower() != ".wav":
            parser.error("Master output must be a WAV file.")
        if (not math.isfinite(args.gain_db) or abs(args.gain_db) > 60
                or not -20 <= args.ceiling_dbtp <= 0):
            parser.error("Use gain within ±60 dB and a true-peak ceiling from -20 to 0 dBTP.")
        target = Path(output)
        if target.exists():
            raise ValueError("Choose an unused output path.")
        render_master(source_path, target, args.gain_db, args.eq, args.ceiling_dbtp,
                      int(stream["sample_rate"]))
        return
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
    except (ValueError, FileExistsError) as error:
        raise SystemExit(str(error)) from None
    except FileNotFoundError as error:
        raise SystemExit(f"Required executable missing: {error.filename}") from None
