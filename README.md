# LocalCast

LocalCast streams a Windows PC desktop to a television browser over your local network.

## Compatibility-first design

- HTTP MJPEG video; **RTSP is not implemented and will not be used**.
- Separate HTTP MP3 system-audio stream using FFmpeg WASAPI loopback.
- Plain HTML `<img>` and `<audio>` elements, avoiding WebRTC and browser streaming frameworks.
- Manual startup only; no Windows service or auto-start task.
- Selectable **1080p / 15 FPS** and **720p / 10 FPS** video profiles.

> Older Panasonic browser compatibility cannot be guaranteed from source inspection alone. MJPEG and MP3 support must be tested on the actual TV. Video and audio are separate streams and are not frame-synchronized.

## Requirements

- Windows 10 or 11.
- Python 3.11 or newer.
- FFmpeg build with `gdigrab`, `wasapi`, and MP3 encoder support.
- PC and TV connected to the same local network.

Install FFmpeg from [ffmpeg.org](https://ffmpeg.org/download.html), and ensure `ffmpeg.exe` is on PATH.

## Install and start

1. Extract the repository.
2. Run `install.bat`.
3. Run `start-localcast.bat`.
4. The console prints the LAN URL. Open it in the TV browser.
5. Try **720p** first if the TV struggles with 1080p.
6. Start system audio separately.

If Windows Firewall asks, allow access on **Private networks only**. Do not expose LocalCast to the public internet.

## HTTP endpoints

- `/` — TV control page
- `/video.mjpg?profile=1080p` — 1080p MJPEG stream
- `/video.mjpg?profile=720p` — 720p MJPEG stream
- `/audio.mp3` — MP3 system-audio stream
- `/health` — basic health response

## Security and limitations

The default listener is `0.0.0.0:8765`, so devices on the LAN can reach it. The initial version has no authentication or TLS. Use only on a trusted private network; set host to `127.0.0.1` in `localcast/config.json` to disable LAN access.

Audio/video synchronization is approximate because the streams are independent. LocalCast does not provide remote keyboard/mouse control, recording, or automatic startup.

## Tests

Run on Windows or another Python platform:

```powershell
py -m unittest discover -s tests -v
```

GitHub Actions runs the unit suite on Windows with Python 3.11, 3.12, and 3.13. CI validates HTTP behavior, command construction, profile selection, and JPEG frame parsing. It does not replace a real FFmpeg capture test or Panasonic TV playback test.
