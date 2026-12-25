# LocalCast

LocalCast streams a Windows PC desktop to a television browser over your local network.

## Compatibility-first design

- HTTP MJPEG video stream (no RTSP, WebRTC, Chromecast, or DLNA).
- Separate HTTP MP3 system-audio stream using FFmpeg WASAPI loopback.
- Plain HTML `<img>` and `<audio>` elements; no JavaScript streaming framework.
- Manual startup; LocalCast does not install an auto-start service.
- Default video profile: 1920x1080 at 15 FPS, with a 1280x720 / 10 FPS fallback.

> MJPEG support varies between older TV browsers. Panasonic compatibility must be tested on the actual TV. Audio/video are separate streams and are not guaranteed to remain frame-synchronized.

## Requirements

- Windows 10 or 11.
- Python 3.11 or newer.
- FFmpeg build with `gdigrab`, `wasapi`, and MP3 encoder support.
- PC and TV connected to the same local network.

Download FFmpeg from [ffmpeg.org](https://ffmpeg.org/download.html), install it, and ensure `ffmpeg.exe` is on PATH.

## Install

1. Extract the project.
2. Run `install.bat`.
3. Edit `localcast/config.json` if you want to change the port or capture profile.

## Start

Run `start-localcast.bat` on the Windows PC. The console prints the LAN address to open on the TV, for example:

`http://192.168.1.20:8765/`

If Windows Firewall asks, allow access on **Private networks only**. Do not expose LocalCast to the public internet.

On the TV, open the printed address in its web browser. Press **Start video** and **Start audio**. If 1080p is too demanding, change the profile in Settings to **720p / 10 FPS**.

## Endpoints

- `/` — control page
- `/video.mjpg` — multipart MJPEG stream
- `/audio.mp3` — MP3 system-audio stream
- `/health` — basic status response

## Security and limitations

LocalCast is intended for a trusted home LAN. The initial version has no authentication or TLS, and anyone who can reach its listening port may view the stream. Bind to `127.0.0.1` in the config if LAN access is not wanted.

The app only streams the desktop and system audio. It does not provide remote keyboard/mouse control, recording, transcoding profiles beyond the configured presets, or automatic startup.

## Development

Run tests with:

```powershell
py -m unittest discover -s tests -v
```

The tests cover HTTP routing and response headers. They do not validate FFmpeg capture or Panasonic TV playback.
