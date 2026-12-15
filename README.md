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
Run `DVA_PREMASTER=/absolute/path/to/premaster.wav python3 app.py`. The server
exposes Streamable HTTP at `/mcp` on port 8000. To connect from ChatGPT, use an
access-controlled HTTPS deployment and register its MCP endpoint through
developer mode. This prototype has no application-level authentication. Keep
the bare server private.

Ask ChatGPT to analyze your premaster. The tool reports measurements and
provides an inline report view. The server operator stages one file with
`DVA_PREMASTER`. Chat attachments, browser playback and in-chat export are
outside this build. The standalone commands above remain available for
audition, waveform and export.
