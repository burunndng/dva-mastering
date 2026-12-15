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


def audition(source, reference, start_a, start_b, seconds, save):
    stereo_stream(reference)
    if not all(math.isfinite(value) and value >= 0 for value in (start_a, start_b)):
        raise ValueError("Audition start times must be finite and nonnegative.")
    if not 3 <= seconds <= 60:
        raise ValueError("Use an audition length between 3 and 60 seconds.")
    with TemporaryDirectory(prefix="dva-ab-") as directory:
        clips = [Path(directory) / f"{label}.wav" for label in ("a", "b")]
        frames = round(seconds * 48000)
        for track, start, clip in zip((source, reference), (start_a, start_b), clips):
            run("ffmpeg", "-nostdin", "-v", "error", "-ss", str(start), "-i", str(track),
                "-map", "0:a:0", "-af", f"aresample=48000,atrim=end_sample={frames}",
                "-c:a", "pcm_f32le", str(clip))
            stream = stereo_stream(clip)
            if int(stream.get("duration_ts") or 0) < frames:
                raise ValueError(f"{track.name} is too short for the selected excerpt.")
        reports = [measure(clip) for clip in clips]
        loudness = [metric(report, "I", "LUFS") for report in reports]
        peaks = [metric(report, "Peak", "dBFS") for report in reports]
        if min(loudness) <= -70:
            raise ValueError("Choose excerpts above the loudness gate.")
        # Attenuate to the quieter excerpt, with extra headroom when either peak requires it.
        target = min(*loudness, *(level - peak - 1 for level, peak in zip(loudness, peaks)))
        gain_a, gain_b = (target - level for level in loudness)
        print(f"A: {source.name} ({gain_a:+.1f} dB) | B: {reference.name} ({gain_b:+.1f} dB)",
              flush=True)
        if save and save.suffix.lower() != ".wav":
            raise ValueError("The audition output must be a WAV file.")
        preview = save or Path(directory) / "audition.wav"
        run("ffmpeg", "-nostdin", "-v", "error", "-n", "-i", str(clips[0]), "-i", str(clips[1]),
            "-filter_complex",
            f"[0:a]volume={gain_a}dB:precision=double[a];"
            f"[1:a]volume={gain_b}dB:precision=double[b];[a][b]concat=n=2:v=0:a=1[out]",
            "-map", "[out]", "-c:a", "pcm_f32le", str(preview))
        if save:
            print(f"Saved A then B to {save}")
        else:
            print(f"Playing A then B in a loop, {seconds:g} seconds each. Press Q to quit.",
                  flush=True)
            run("ffplay", "-loop", "0", "-showmode", "1", str(preview))


def render_master(source, output, gain, eq, ceiling, sample_rate, compressor, limiter):
    filters = []
    if eq:
        freq, q, boost = eq
        if not (0 < freq < sample_rate / 2 and 0.1 <= q <= 20 and -24 <= boost <= 24):
            raise ValueError("EQ requires a frequency below Nyquist, Q from 0.1 to 20, and ±24 dB gain.")
        filters.append(f"equalizer=f={freq}:t=q:w={q}:g={boost}:r=f64")
    if compressor:
        threshold, ratio, attack, release = compressor
        if not (-60 <= threshold <= 0 and 1 <= ratio <= 20
                and 0.01 <= attack <= 2000 and 0.01 <= release <= 9000):
            raise ValueError("Compressor ranges: threshold −60 to 0 dBFS, ratio 1 to 20, "
                             "attack 0.01 to 2000 ms, release 0.01 to 9000 ms.")
        filters.append(f"acompressor=threshold={10 ** (threshold / 20)}:ratio={ratio}:"
                       f"attack={attack}:release={release}:link=maximum:detection=rms:makeup=1")
    filters.append(f"volume={gain}dB:precision=double")
    if limiter:
        limit = 10 ** ((ceiling - 0.3) / 20)
        filters.extend([f"aresample={4 * sample_rate}",
                        f"alimiter=limit={limit}:attack=5:release=50:level=0:latency=1",
                        f"aresample={sample_rate}"])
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
    parser.add_argument("action", choices=["analyze", "play", "waveform", "export", "compare", "ab", "master"])
    parser.add_argument("source", type=Path)
    parser.add_argument("output", nargs="?", type=Path)
    parser.add_argument("--gain-db", type=float, default=0.0)
    parser.add_argument("--eq", nargs=3, type=float, metavar=("HZ", "Q", "DB"))
    parser.add_argument("--ceiling-dbtp", type=float, default=-1.0)
    parser.add_argument("--start-a", type=float, default=0.0)
    parser.add_argument("--start-b", type=float, default=0.0)
    parser.add_argument("--seconds", type=float, default=10.0)
    parser.add_argument("--save-audition", type=Path)
    parser.add_argument("--compress", nargs=4, type=float,
                        metavar=("THRESHOLD_DBFS", "RATIO", "ATTACK_MS", "RELEASE_MS"))
    parser.add_argument("--limit", action="store_true")
    args = parser.parse_args()
    source_path = args.source.resolve()
    source = str(source_path)
    stream = stereo_stream(source_path)
    if args.action in {"compare", "ab"}:
        if not args.output:
            parser.error("Supply a reference file after the premaster.")
        reference = args.output.resolve()
        if args.action == "compare":
            compare(source_path, reference)
        else:
            audition(source_path, reference, args.start_a, args.start_b,
                     args.seconds, args.save_audition)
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
                      int(stream["sample_rate"]), args.compress, args.limit)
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
