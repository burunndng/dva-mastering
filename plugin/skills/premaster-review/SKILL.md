---
name: premaster-review
description: Analyze or compare finished stereo mixes and reference masters in ChatGPT Work Mode.
---

Use the authorized attachment or Library file selected by the user. Work on a scratch copy. Probe the first audio stream with FFprobe and report sample rate, channel count and duration. This workflow is for stereo masters.

When FFmpeg is available, measure the full first audio stream with `ffmpeg -nostdin -hide_banner -i INPUT -map 0:a:0 -af ebur128=peak=true -f null -`. Read integrated loudness, loudness range and true peak from the final summary. Describe true peak in dBTP. Never estimate measurements from a filename or make up results when the audio or executable is unavailable.

For a reference comparison, measure both files and report the gain offset needed to loudness-match them. Distinguish measured differences from listening observations. Offer conservative, editable mastering suggestions based on the user's goal and available evidence. A stereo premaster alone cannot reliably isolate kick and bass.

For requested exports preserve the original. Use new output paths, keep the source sample rate unless requested otherwise, and remeasure the rendered file. Follow the active workspace file delivery rules. This workflow uses the Work Mode executor and has no hosted MCP widget.
