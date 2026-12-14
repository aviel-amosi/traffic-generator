# Third-party software

The folder `iperf_web/windows/` redistributes two unmodified binaries so the tool works right after cloning:

| File | Project | License | Source |
|---|---|---|---|
| `iperf3.exe` (3.1.3, win64) | iperf3 by ESnet / LBNL | BSD 3-Clause | https://github.com/esnet/iperf |
| `cygwin1.dll` | Cygwin runtime (needed by the iperf3 Windows build) | LGPLv3 | https://cygwin.com/ — source: https://cygwin.com/git/newlib-cygwin.git |

The folder `tools/ffmpeg/` holds unmodified FFmpeg binaries, so the video works on a PC without internet.
They are **not in git** (each file is about 220 MB, over GitHub's 100 MB limit): the folder travels with a copy of
the project folder. `tools/ffmpeg/LICENSE` and `tools/ffmpeg/README.txt` (build details) are kept next to them.

| File | Project | License | Source |
|---|---|---|---|
| `ffmpeg.exe`, `ffprobe.exe` (9.1 full build, win64, from www.gyan.dev; `ffplay.exe` left out to save 220 MB) | FFmpeg | GPLv3 | https://ffmpeg.org — source: https://github.com/FFmpeg/FFmpeg |

All rights to these binaries belong to their respective authors.
