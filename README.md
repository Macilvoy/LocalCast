# LocalCast

LocalCast streams a Windows PC desktop and system audio to a television browser over your local network.

## TV experience

- The TV page fills the entire screen and starts desktop video and system audio automatically when opened.
- The first playback attempt is automatic. Some older TV browsers block unmuted autoplay; if that happens, press **Enable sound** once on the TV remote.
- Video quality can be switched between **1080p / 15 FPS** and **720p / 10 FPS** without leaving the page.
- Use **Reconnect** if either stream drops. Full-screen mode is requested automatically and can also be selected manually.
- HTTP MJPEG video and HTTP MP3 audio; **RTSP is not implemented and will not be used**.
- Video and audio are separate streams and are not frame-synchronized.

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
4. Open the printed LAN URL in the TV browser.
5. If audio does not start automatically, press **Enable sound** once. Confirm the TV is using the intended audio output and that Windows is playing sound through its default output device.

If Windows Firewall asks, allow access on **Private networks only**. Do not expose LocalCast to the public internet.

## Audio troubleshooting

LocalCast captures the Windows default playback device using WASAPI loopback. Make sure Windows is actually sending sound to the device selected as the default output. If the default device is not the one you want, set `audio.device` in `localcast/config.json` to the exact WASAPI playback device name. The default is `default`.

The MP3 output is configured for low-latency streaming without Xing/ID3 headers. Older TV browsers can still differ in their support for continuous MP3 streams.

## HTTP endpoints

- `/` — full-screen TV page
- `/video.mjpg?profile=1080p` — 1080p MJPEG stream
- `/video.mjpg?profile=720p` — 720p MJPEG stream
- `/audio.mp3` — MP3 system-audio stream
- `/health` — basic health response

## Security and limitations

The default listener is `0.0.0.0:8765`, so devices on the LAN can reach it. The initial version has no authentication or TLS. Use only on a trusted private network; set host to `127.0.0.1` in `localcast/config.json` to disable LAN access.

LocalCast does not provide remote keyboard/mouse control, recording, or automatic startup.

## Tests

Run on Windows or another Python platform:

```powershell
py -m unittest discover -s tests -v
```

GitHub Actions runs the unit suite on Windows with Python 3.11, 3.12, and 3.13. CI validates HTTP behavior, command construction, profile selection, and JPEG frame parsing. It does not replace a real FFmpeg capture test or Panasonic TV playback test.
