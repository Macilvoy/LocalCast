# LocalCast

LocalCast streams your Windows desktop and system audio to a television browser over your private local network.

## TV experience

- Full-viewport cinema-style player with a minimal overlay that fades away.
- Starts video and attempts audio automatically when the TV page loads.
- Older TV browsers may block audible autoplay. If that happens, select **Start sound** once with the TV remote.
- Starts at **720p / 30 FPS** for smoother motion. Switch to **1080p / 30 FPS** for sharper output or **720p / 15 FPS** for a lighter compatibility mode.
- Reconnect restarts both streams. Fullscreen is requested automatically where supported; the player fills the browser viewport otherwise.
- HTTP MJPEG video and HTTP MP3 audio. **RTSP is not implemented and will not be used.**
- Audio and video are separate streams; precise lip-sync is not guaranteed.

## Requirements and setup

Windows 10/11, Python 3.11+, FFmpeg with `gdigrab`, `wasapi`, and `libmp3lame`, and PC/TV on the same LAN. Install FFmpeg from [ffmpeg.org](https://ffmpeg.org/download.html) and add it to PATH.

Run `install.bat`, then `start-localcast.bat`, and open the printed LAN URL on the TV. If autoplay is blocked, select **Start sound** once. Allow Windows Firewall access on **Private networks only**.

## Audio troubleshooting

WASAPI loopback captures the Windows default playback device. Windows must be actively playing through that output. Change `audio.device` in `localcast/config.json` to the exact WASAPI device name if needed. Audio is MP3 at 192 kbps / 48 kHz. Some older TV browsers may not support continuous MP3 streams reliably.

## Video performance

720p/30 FPS is the default for smoother motion and lower LAN bandwidth. 1080p/30 FPS needs more CPU and network throughput; switch to 720p/30 FPS if it stutters. Actual FPS depends on PC capture/encoding load, Wi-Fi quality, and the TV MJPEG decoder.

## Endpoints

- `/` — full-screen TV player
- `/video.mjpg?profile=720p30` — 720p / 30 FPS
- `/video.mjpg?profile=1080p30` — 1080p / 30 FPS
- `/video.mjpg?profile=720p15` — 720p / 15 FPS
- `/audio.mp3` — system audio
- `/health` — health response

## Security

The default listener is `0.0.0.0:8765`, accessible on the LAN. No authentication or TLS is provided; use only on a trusted private network. Set host to `127.0.0.1` to disable LAN access.

## Tests

Run `py -m unittest discover -s tests -v`. GitHub Actions runs on Windows with Python 3.11, 3.12, and 3.13. CI does not replace real FFmpeg capture or Panasonic TV playback tests.
