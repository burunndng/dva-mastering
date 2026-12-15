# DVA Mastering foundation

Requires Python 3, FFmpeg, FFprobe and FFplay. Run from this directory.

```sh
python3 mastering.py analyze premaster.wav
python3 mastering.py play premaster.wav
python3 mastering.py waveform premaster.wav waveform.png
python3 mastering.py export premaster.wav review.wav
python3 mastering.py export premaster.wav review.flac
```

The prototype uses the first stereo audio stream. Analysis reports integrated LUFS,
loudness range and true peak. Playback opens an FFplay waveform window and needs
an audio device. Export preserves sample rate and applies no mastering processing.
WAV is 32-bit float. FLAC uses 24-bit PCM and may quantize or clip floating-point
sources. Output paths must be new. The native UI and processing engine are later
milestones.

## ChatGPT app

Install the server dependency with `python3 -m pip install -r requirements.txt`.
Run `python3 app.py`. The server
exposes Streamable HTTP at `/mcp` on port 8000. To connect from ChatGPT, use an
access-controlled HTTPS deployment and register its MCP endpoint through
developer mode. This prototype has no application-level authentication. Keep
the bare server private.

The MCP tool currently reports measurements for a synthetic tone and provides
an inline report view. It does not read staged private files. Chat attachments,
browser playback and in-chat export through the MCP tool are
outside this build. The standalone commands above remain available for
audition, waveform and export.

## Vercel

Import this repository into Vercel with the FastAPI framework preset and keep
the project root at the repository root. The deployment exposes /mcp.
The Python dependency imageio-ffmpeg supplies FFmpeg on Linux.

The hosted Vercel version measures a five-second synthetic stereo tone and
returns the inline report. This lets you test the MCP connection without a
private audio file. Attached tracks still use the private Work Mode plugin.
The Vercel prototype has no upload flow or user authentication. Keep the hosted
endpoint on demo data until both are in place.

## Reference comparison and first mastering pass

```sh
python3 mastering.py compare premaster.wav reference.wav
python3 mastering.py master premaster.wav master.wav --gain-db -2 --eq 300 1 -1.5
```

Compare reports integrated loudness, loudness range and true peak for both
files, then prints the gain needed to match integrated loudness. It measures
the full files, so compare tracks or excerpts with similar musical content.

Master supports a parametric EQ bank, followed by optional dynamics and output gain. It preserves the sample rate and renders to stereo
32-bit float WAV. It measures the render and only saves it if it meets the
true-peak ceiling reported by FFmpeg. The default is -1 dBTP. Use
`--ceiling-dbtp` to set another ceiling. The ceiling check uses FFmpeg's
reported 0.1 dB precision. Adjust gain and rerun if the render exceeds it.

## Audition and dynamics

```sh
python3 mastering.py ab premaster.wav reference.wav --start-a 35 --start-b 42 --seconds 12
python3 mastering.py master premaster.wav master.wav --compress -18 1.5 20 150 --gain-db 2 --limit
```

A/B measures the selected excerpts and attenuates them to a shared listening
level. Playback loops A then B in FFplay. Use Q to quit. Choose start times
that put comparable sections side by side. Pass `--save-audition comparison.wav`
to write the sequence instead of opening FFplay.

Compression takes threshold in dBFS, ratio, attack in milliseconds, and
release in milliseconds. The order is EQ, linked stereo RMS compression,
output gain, then optional lookahead limiting at four times the source
sample rate. The limiter leaves 0.3 dB of margin before downsampling. The
final WAV still has to pass the measured true-peak ceiling.

## Parametric EQ bank

```sh
python3 mastering.py master premaster.wav master.wav \
  --band high-pass 25 0.707 12 \
  --band low-shelf 90 0.707 1 \
  --band bell 320 1.4 -2 \
  --band high-shelf 8500 0.707 0.8
```

Repeat `--band TYPE HZ Q DB_OR_SLOPE` to build the chain in order. Bell and
shelf bands take gain in dB. High-pass and low-pass bands take a slope of
6 or 12 dB per octave. Use `--bypass-band 3` to omit the third band from
a render. Repeat the flag to bypass more bands. Existing `--eq HZ Q DB`
options still work and add bell bands before the typed bands.

## Dynamic EQ and mid/side

```sh
python3 mastering.py master premaster.wav master.wav \
  --dynamic 3200 2 -30 6 15 120 \
  --mid-band bell 250 1 -1.5 \
  --side-band high-pass 90 0.707 12 \
  --side-dynamic 7000 2 -34 4 12 100 --limit
```

Dynamic bands cut above threshold. The arguments are frequency in Hz, Q,
detector threshold in dBFS, maximum center cut in dB, attack in ms, and
release in ms. Threshold applies to the filtered detector signal.
Each band detects at its own center frequency. Stereo dynamic bands
detect on each channel independently.

Use repeatable `--mid-band` and `--side-band` for static EQ. Use
`--mid-dynamic` and `--side-dynamic` for dynamic EQ. Stereo EQ runs first.
Within each route, static bands precede dynamic bands. The mid and side
signals are decoded back to stereo before compression, gain, and limiting.

## Stereo, multiband and color

```sh
python3 mastering.py correlation premaster.wav
python3 mastering.py mono premaster.wav
python3 mastering.py master premaster.wav master.wav --width 1.1 \
  --crossover 200 3000 --low-compress -22 2 20 150 \
  --mid-compress -20 1.5 20 150 --high-compress -18 1.5 10 120 \
  --saturate-db 3 --clip-dbt -3 --limit
```

Correlation reports a full-track energy-weighted correlation coefficient.
Mono audition uses FFplay. Width 0 is mono, 1 is unchanged, and 2 doubles
the side signal. Multiband uses a three-band fourth-order crossover. Omit a
band's compressor to bypass compression for that band. A crossover can alter
phase even when the recombined magnitude is flat.

Saturation uses 4× oversampled tanh with drive and compensating output gain.
The hard clipper uses a dBFS threshold and 4× oversampling. Limiting and
true-peak verification remain available after both. Effects are offline.

## Browser studio

Open the root page or index.html in a Web Audio browser. The studio processes
audio locally. Add, bypass or remove EQ bands and select stereo, mid or side.
Bell bands can optionally apply a dynamic cut, detected from a band-pass of the
original audio, with per-band threshold, ratio, range, attack and release. This
is an offline feed-forward prototype: it does not detect audio after preceding
processors or display gain reduction, and has not been validated in a browser
or benchmarked on full-length tracks.
Use the linked compressor and three band ratios with shared timing and threshold.
The browser uses first-order complementary splits at 150 Hz and 3 kHz.
Width, gain, saturation, clipping and sample-peak limiting follow the EQ.
Clip at 0 and saturation drive at 0 bypass those stages.

Render to audition or download a 24-bit PCM WAV. The decoder uses the rate from
RIFF WAV headers and defaults to 48 kHz for other formats. Browser effects use
native-rate processing and sample peaks. Use the CLI for oversampling, dynamic
EQ, LUFS and true-peak checks.

The optional A/B monitor match attenuates the louder version using whole-track
stereo RMS; it does not change the export, measure LUFS or guarantee seamless
switching. Matching is unavailable until a master has been rendered. Click the
waveform to seek, or set loop start and end points from the current playback
position. Loop timing uses media time updates and is not sample-accurate.
