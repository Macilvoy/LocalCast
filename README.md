# LocalCast

LocalCast streams your Windows desktop and system audio to a television browser over your private local network.

## TV experience

- Full-viewport cinema-style player with a minimal overlay that fades away.
- Starts video and attempts audio automatically when the TV page loads.
- Older TV browsers may block audible autoplay. If that happens, select **Start sound** once with the TV remote.
- Starts in **Panasonic mode (480p / 15 FPS)**, a deliberately light MJPEG stream for older TV browsers. Choose 480p / 24 FPS or 720p+ profiles if the TV can handle more.
- Captures the entire Windows desktop, then scales it to the selected output resolution without cropping; aspect ratio is preserved with letterboxing where needed.
- Reconnect restarts both streams. Fullscreen is requested automatically where supported; the player fills the browser viewport otherwise.
- Default TV video uses low-latency H.264 in fragmented MP4 (`/video.mp4`) to target the TV's hardware decoder; MJPEG remains available as a fallback at `/video.mjpg`. Audio remains a separate MP3 stream, so lip-sync is not guaranteed. **RTSP is not implemented and will not be used.**
- Audio and video are separate streams; precise lip-sync is not guaranteed.

## Requirements and setup

Windows 10/11, Python 3.11+, FFmpeg with `gdigrab` and `libmp3lame`, and PC/TV on the same LAN. LocalCast uses the `soundcard` Python package for native Windows WASAPI loopback capture; FFmpeg only encodes the captured PCM as MP3. Install FFmpeg from [ffmpeg.org](https://ffmpeg.org/download.html) and add it to PATH.

Run `install.bat`, then `start-localcast.bat`, and open the printed LAN URL on the TV. If autoplay is blocked, select **Start sound** once. Allow Windows Firewall access on **Private networks only**.

## Audio troubleshooting

LocalCast lists the Windows playback/render devices in the TV player’s **Audio output** selector. Choose the PC speakers, HDMI output, TV audio device, or another available Windows output; changing the selection restarts audio capture using that device. The default Windows output is preselected. Capture uses native WASAPI loopback, then encodes it as MP3. Windows must be actively playing through the selected output. You can also set `audio.device` in `localcast/config.json` to a device name as the startup default. Audio is MP3 at 192 kbps / 48 kHz. If capture cannot start, the server returns an HTTP error and logs the cause instead of silently serving an empty stream. Some older TV browsers may not support continuous MP3 streams reliably.

## Video performance

Panasonic mode defaults to 480p/15 FPS H.264 Baseline in fragmented MP4 at a modest bitrate. The TX-32JSW354 manual documents H.264 for USB playback, but does not guarantee browser playback; the live MP4 path still needs verification on the TV. MJPEG remains available as a fallback. Actual FPS depends on PC capture/encoding load, Wi-Fi quality, and browser decoder support.

## Endpoints

- `/` — full-screen TV player
- `/video.mp4?profile=480p15` — Panasonic-friendly H.264 fragmented MP4, 480p / 15 FPS (default)\n- `/video.mjpg?profile=480p15` — MJPEG fallback, 480p / 15 FPS
- `/video.mjpg?profile=480p24` — 480p / 24 FPS
- `/video.mjpg?profile=720p60` — 720p / 60 FPS
- `/video.mjpg?profile=1080p60` — 1080p / 60 FPS
- `/video.mjpg?profile=720p30` — 720p / 30 FPS
- `/video.mjpg?profile=1080p30` — 1080p / 30 FPS
- `/video.mjpg?profile=720p15` — 720p / 15 FPS
- `/audio-devices` — available Windows playback devices (JSON)
- `/audio.mp3?device=DEVICE_NAME` — system audio from the selected playback device
- `/health` — health response

## Security

The default listener is `0.0.0.0:8765`, accessible on the LAN. No authentication or TLS is provided; use only on a trusted private network. Set host to `127.0.0.1` to disable LAN access.

## Tests

Run `py -m unittest discover -s tests -v`. GitHub Actions runs on Windows with Python 3.11, 3.12, and 3.13. CI does not replace real FFmpeg capture or Panasonic TV playback tests.
