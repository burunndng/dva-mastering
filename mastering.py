"""DVA Mastering foundation, using FFmpeg and FFplay."""
import argparse
import array
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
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


EQ_FILTERS = {
    "bell": "equalizer",
    "low-shelf": "lowshelf",
    "high-shelf": "highshelf",
    "high-pass": "highpass",
    "low-pass": "lowpass",
}


def eq_filters(bands, bypass, sample_rate):
    if any(index < 1 or index > len(bands) for index in bypass):
        raise ValueError("Each bypass index must identify an existing EQ band, starting at 1.")
    filters = []
    for index, (kind, frequency, q, amount) in enumerate(bands, 1):
        if kind not in EQ_FILTERS:
            raise ValueError(f"Band {index}: choose {', '.join(EQ_FILTERS)}.")
        try:
            frequency, q, amount = map(float, (frequency, q, amount))
        except ValueError:
            raise ValueError(f"Band {index}: frequency, Q, and gain or slope must be numeric.") from None
        if not (0 < frequency < sample_rate / 2 and 0.1 <= q <= 20):
            raise ValueError(f"Band {index}: use frequency below Nyquist and Q from 0.1 to 20.")
        if kind in {"high-pass", "low-pass"}:
            if amount not in {6, 12}:
                raise ValueError(f"Band {index}: use a cut slope of 6 or 12 dB/octave.")
            extra = f"p={int(amount / 6)}"
        else:
            if not -24 <= amount <= 24:
                raise ValueError(f"Band {index}: use gain within ±24 dB.")
            extra = f"g={amount}"
        if index not in bypass:
            filters.append(f"{EQ_FILTERS[kind]}=f={frequency}:t=q:w={q}:{extra}:r=f64")
    return filters


def dynamic_filters(bands, sample_rate):
    filters = []
    for frequency, q, threshold, depth, attack, release in bands:
        if not (2 <= frequency < sample_rate / 2 and 0.1 <= q <= 20
                and -80 <= threshold <= 0 and 2 <= depth <= 24
                and 0.01 <= attack <= 2000 and 0.01 <= release <= 2000):
            raise ValueError("Dynamic EQ expects frequency from 2 Hz to below Nyquist, Q 0.1–20, "
                             "threshold −80 to 0, max cut 2–24, and attack/release 0.01–2000 ms.")
        # FFmpeg applies the bell gain twice at its center frequency.
        filters.append(
            f"adynamicequalizer=mode=cutabove:auto=disabled:precision=double:"
            f"dfrequency={frequency}:tfrequency={frequency}:dqfactor={q}:tqfactor={q}:"
            f"threshold={10 ** (threshold / 20)}:ratio=0.5:range={depth / 2}:attack={attack}:release={release}"
        )
    return filters


def mid_side_graph(stereo, mid, side):
    nodes = []
    if stereo:
        nodes.append("[0:a:0]" + ",".join(stereo) + "[stereo]")
    source = "stereo" if stereo else "0:a:0"
    nodes.append(f"[{source}]asplit=2[left_right_for_mid][left_right_for_side]")
    nodes.append("[left_right_for_mid]pan=mono|c0=0.5*c0+0.5*c1" +
                 "".join(f",{item}" for item in mid) + "[mid]")
    nodes.append("[left_right_for_side]pan=mono|c0=0.5*c0-0.5*c1" +
                 "".join(f",{item}" for item in side) + "[side]")
    nodes.append("[mid][side]join=inputs=2:channel_layout=stereo:map=0.0-FL|1.0-FR,"
                 "pan=stereo|c0=c0+c1|c1=c0-c1")
    return ";".join(nodes)


def correlation(source):
    process = subprocess.Popen(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(source), "-map", "0:a:0",
         "-acodec", "pcm_f32le", "-f", "f32le", "-"],
        stdout=subprocess.PIPE,
    )
    left_energy = right_energy = cross = 0.0
    remainder = b""
    while chunk := process.stdout.read(65536):
        data = remainder + chunk
        remainder = data[len(data) // 8 * 8:]
        samples = array.array("f")
        samples.frombytes(data[:len(data) // 8 * 8])
        if sys.byteorder != "little":
            samples.byteswap()
        for left, right in zip(samples[0::2], samples[1::2]):
            left_energy += left * left
            right_energy += right * right
            cross += left * right
    if process.wait():
        raise ValueError("Could not decode audio for correlation.")
    if not left_energy or not right_energy:
        return None
    return cross / math.sqrt(left_energy * right_energy)


def multiband_graph(crossover, controls, sample_rate):
    low, high = crossover
    if not 20 <= low < high < sample_rate / 2:
        raise ValueError("Crossover frequencies must ascend from 20 Hz and stay below Nyquist.")
    nodes = [f"acrossover=split={low} {high}:order=4th:precision=double[low][mid][high]"]
    for name, settings in zip(("low", "mid", "high"), controls):
        if settings:
            threshold, ratio, attack, release = settings
            if not (-60 <= threshold <= 0 and 1 <= ratio <= 20
                    and 0.01 <= attack <= 2000 and 0.01 <= release <= 9000):
                raise ValueError(f"Invalid {name} multiband compressor settings.")
            effect = (f"acompressor=threshold={10 ** (threshold / 20)}:ratio={ratio}:"
                      f"attack={attack}:release={release}:link=maximum:detection=rms")
        else:
            effect = "anull"
        nodes.append(f"[{name}]{effect}[{name}_done]")
    nodes.append("[low_done][mid_done][high_done]amix=inputs=3:normalize=0:duration=longest")
    return ";".join(nodes)


def render_master(source, output, gain, filters, ceiling, sample_rate, compressor, limiter, mid, side, width, crossover, multiband, saturation, clip):
    stereo = filters
    filters = []
    if width != 1:
        filters.append(f"pan=stereo|c0={0.5 * (1 + width)}*c0+{0.5 * (1 - width)}*c1|"
                       f"c1={0.5 * (1 - width)}*c0+{0.5 * (1 + width)}*c1")
    if compressor:
        threshold, ratio, attack, release = compressor
        if not (-60 <= threshold <= 0 and 1 <= ratio <= 20
                and 0.01 <= attack <= 2000 and 0.01 <= release <= 9000):
            raise ValueError("Compressor ranges: threshold −60 to 0 dBFS, ratio 1 to 20, "
                             "attack 0.01 to 2000 ms, release 0.01 to 9000 ms.")
        filters.append(f"acompressor=threshold={10 ** (threshold / 20)}:ratio={ratio}:"
                       f"attack={attack}:release={release}:link=maximum:detection=rms:makeup=1")
    filters.append(f"volume={gain}dB:precision=double")
    if saturation is not None or clip is not None:
        filters.append(f"aresample={4 * sample_rate}")
    if saturation is not None:
        if not 0 <= saturation <= 24:
            raise ValueError("Saturation drive must be between 0 and 24 dB.")
        filters.extend([f"volume={saturation}dB:precision=double",
                        "asoftclip=type=tanh",
                        f"volume={-saturation}dB:precision=double"])
    if clip is not None:
        if not -24 <= clip <= 0:
            raise ValueError("Clip threshold must be between -24 and 0 dBFS.")
        filters.append(f"asoftclip=type=hard:threshold={10 ** (clip / 20)}")
    if saturation is not None or clip is not None:
        filters.append(f"aresample={sample_rate}")
    if limiter:
        limit = 10 ** ((ceiling - 0.3) / 20)
        filters.extend([f"aresample={4 * sample_rate}",
                        f"alimiter=limit={limit}:attack=5:release=50:level=0:latency=1",
                        f"aresample={sample_rate}"])
    with TemporaryDirectory(prefix=".dva-", dir=output.parent) as directory:
        staged = Path(directory) / "master.wav"
        command = ffmpeg_input(source)[:-2]
        if mid or side:
            graph = mid_side_graph(stereo, mid, side) + "[eq]"
        else:
            graph = "[0:a:0]" + ",".join(stereo or ["anull"]) + "[eq]"
        if crossover:
            graph += ";[eq]" + multiband_graph(crossover, multiband, sample_rate) + "[bands]"
            input_label = "bands"
        else:
            input_label = "eq"
        graph += f";[{input_label}]" + ",".join(filters) + "[out]"
        routing = ["-filter_complex", graph, "-map", "[out]"]
        run(*command, "-loglevel", "error", *routing,
            "-map_metadata", "-1", "-c:a", "pcm_f32le", str(staged))
        report = measure(staged)
        peak = metric(report, "Peak", "dBFS")
        if peak + 0.05 > ceiling:
            raise ValueError(f"Rendered true peak is {peak:.1f} dBTP, too close to or above the {ceiling:.1f} dBTP ceiling at meter precision.")
        os.link(staged, output)
    print(f"Saved {output}\n{report}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["analyze", "play", "waveform", "export", "compare", "ab", "master", "correlation", "mono"])
    parser.add_argument("source", type=Path)
    parser.add_argument("output", nargs="?", type=Path)
    parser.add_argument("--gain-db", type=float, default=0.0)
    parser.add_argument("--eq", action="append", nargs=3, type=float, metavar=("HZ", "Q", "DB"),
                        help="Add a bell band before any --band entries.")
    parser.add_argument("--band", action="append", nargs=4, metavar=("TYPE", "HZ", "Q", "DB_OR_SLOPE"),
                        help="Add an EQ band. TYPE is bell, low-shelf, high-shelf, high-pass, or low-pass.")
    parser.add_argument("--bypass-band", action="append", type=int,
                        help="Bypass one EQ band by its 1-based index. Repeat as needed.")
    for channel in ("mid", "side"):
        parser.add_argument(f"--{channel}-band", action="append", nargs=4, default=[],
                            metavar=("TYPE", "HZ", "Q", "DB_OR_SLOPE"))
    for flag in ("dynamic", "mid-dynamic", "side-dynamic"):
        parser.add_argument(f"--{flag}", action="append", nargs=6, type=float, default=[],
                            metavar=("HZ", "Q", "THRESHOLD", "MAX_CUT_DB", "ATTACK_MS", "RELEASE_MS"))
    parser.add_argument("--ceiling-dbtp", type=float, default=-1.0)
    parser.add_argument("--start-a", type=float, default=0.0)
    parser.add_argument("--start-b", type=float, default=0.0)
    parser.add_argument("--seconds", type=float, default=10.0)
    parser.add_argument("--save-audition", type=Path)
    parser.add_argument("--compress", nargs=4, type=float,
                        metavar=("THRESHOLD_DBFS", "RATIO", "ATTACK_MS", "RELEASE_MS"))
    parser.add_argument("--limit", action="store_true")
    parser.add_argument("--saturate-db", type=float)
    parser.add_argument("--clip-dbt", type=float, help="Clip threshold in dBFS.")
    parser.add_argument("--width", type=float, default=1.0)
    parser.add_argument("--crossover", nargs=2, type=float, metavar=("LOW_HZ", "HIGH_HZ"))
    for band in ("low", "mid", "high"):
        parser.add_argument(f"--{band}-compress", nargs=4, type=float,
                            metavar=("THRESHOLD_DBFS", "RATIO", "ATTACK_MS", "RELEASE_MS"))
    args = parser.parse_args()
    if args.action != "master" and (args.compress or args.limit or args.gain_db != 0
            or args.saturate_db is not None or args.clip_dbt is not None or args.width != 1
            or args.crossover or args.low_compress or args.mid_compress or args.high_compress
            or args.ceiling_dbtp != -1):
        parser.error("Processing controls require the master action.")
    if args.action != "master" and (args.eq or args.band or args.bypass_band or args.mid_band
                                    or args.side_band or args.dynamic or args.mid_dynamic or args.side_dynamic):
        parser.error("EQ settings apply to the master action.")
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
    if args.action == "correlation":
        value = correlation(source_path)
        print(f"Stereo correlation: {value:+.4f}" if value is not None else
              "Stereo correlation undefined: one or both channels are silent.")
        return
    if args.action == "mono":
        run("ffplay", "-autoexit", "-showmode", "1", "-af",
            "pan=stereo|c0=0.5*c0+0.5*c1|c1=0.5*c0+0.5*c1", source)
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
        sample_rate = int(stream["sample_rate"])
        bands = [("bell", *band) for band in (args.eq or [])] + (args.band or [])
        filters = eq_filters(bands, set(args.bypass_band or []), sample_rate)
        filters.extend(dynamic_filters(args.dynamic, sample_rate))
        mid = eq_filters(args.mid_band, set(), sample_rate) + dynamic_filters(args.mid_dynamic, sample_rate)
        side = eq_filters(args.side_band, set(), sample_rate) + dynamic_filters(args.side_dynamic, sample_rate)
        if not math.isfinite(args.width) or not 0 <= args.width <= 2:
            parser.error("Width must be between 0 and 2.")
        multiband = (args.low_compress, args.mid_compress, args.high_compress)
        if any(multiband) and not args.crossover:
            parser.error("Multiband compression requires --crossover.")
        render_master(source_path, target, args.gain_db, filters, args.ceiling_dbtp,
                      sample_rate, args.compress, args.limit, mid, side, args.width,
                      args.crossover, multiband, args.saturate_db, args.clip_dbt)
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
