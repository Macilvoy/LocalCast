# LocalCast

LocalCast streams your Windows desktop and system audio to a television over your private local network, using a browser fallback or an experimental native DLNA route.

## TV experience

- Full-viewport cinema-style player with a minimal overlay that fades away.
- Starts video and attempts audio automatically when the TV page loads.
- Older TV browsers may block audible autoplay. If that happens, select **Start sound** once with the TV remote.
- Starts in **low-bandwidth mode (360p / 12 FPS)** when accessed through an HTTPS tunnel. Choose **Panasonic mode (480p / 15 FPS)** only on a direct local-network connection. MJPEG is CPU- and bandwidth-intensive; avoid high-resolution/high-frame-rate settings, especially through a tunnel.
- An experimental H.264 fragmented-MP4 endpoint is available for compatibility testing, but it is not used by the TV player because playback was unreliable in the target browser.
- Captures the entire Windows desktop, then scales it to the selected output resolution without cropping; aspect ratio is preserved with letterboxing where needed.
- Reconnect restarts both streams. Fullscreen is requested automatically where supported; the player fills the browser viewport otherwise.
- Audio and video are separate streams; precise lip-sync is not guaranteed.

## Panasonic Audio Video Sharing (DLNA)

LocalCast also advertises itself as a UPnP/DLNA media server on the local network. On the TV, enable **Settings → System → More → Audio Video Sharing**, then open **Sources → Audio Video Sharing**. Select **LocalCast Desktop Stream**, then open **Live Desktop + Audio**. This route uses one H.264 Baseline + AAC MPEG-TS stream rather than separate MJPEG and MP3 browser streams.

The live item is intentionally exposed as a continuous HTTP media resource. Some DLNA televisions only accept finite files from a media server, so live playback compatibility is not guaranteed until tested on the actual TV. If the item appears but does not start, or starts and stops, use the browser player as a fallback and report the TV's exact behavior.

DLNA discovery uses UDP multicast port 1900; media playback uses the configured LocalCast HTTP port (8765 by default). Allow LocalCast/Python through Windows Firewall on your **Private** network for both UDP 1900 and TCP 8765. Keep the PC and TV on the same non-guest LAN.

## Requirements and setup

Windows 10/11, Python 3.11+, FFmpeg with `gdigrab` and `libmp3lame`, and PC/TV on the same LAN. LocalCast uses the `soundcard` Python package for native Windows WASAPI loopback capture; FFmpeg only encodes the captured PCM as MP3. Install FFmpeg from [ffmpeg.org](https://ffmpeg.org/download.html) and add it to PATH.

Run `install.bat`, then `start-localcast.bat`, and open the printed LAN URL on the TV. If autoplay is blocked, select **Start sound** once. Allow Windows Firewall access on **Private networks only**.

## Audio troubleshooting

LocalCast lists the Windows playback/render devices in the TV player’s **Audio output** selector. Choose the PC speakers, HDMI output, TV audio device, or another available Windows output; changing the selection restarts audio capture using that device. The default Windows output is preselected. Capture uses native WASAPI loopback, then encodes it as MP3. Windows must be actively playing through the selected output. You can also set `audio.device` in `localcast/config.json` to a device name as the startup default. Audio is MP3 at 192 kbps / 48 kHz. If capture cannot start, the server returns an HTTP error and logs the cause instead of silently serving an empty stream. Some older TV browsers may not support continuous MP3 streams reliably.

## Video performance

The browser player starts at 360p/12 FPS for HTTPS-tunnel use to reduce bandwidth. On the same LAN, choose Panasonic 480p/15 FPS. MJPEG sends a full JPEG image for every frame, so 480p/15 can already consume several megabits per second; 1080p/60 can exceed typical home uplink capacity by a wide margin. Cloudflare Tunnel is useful for HTTPS reachability but is not the preferred transport for continuous live video. For the lowest latency, use a direct LAN media path such as the native DLNA stream when the TV supports it. The experimental `/video.mp4` endpoint emits H.264 Baseline fragmented MP4, but direct live MP4 playback was unreliable on the target TV browser and is not selected by the player. The TX-32JSW354 manual lists H.264 for USB playback; that does not establish browser-streaming support. Actual performance depends on PC capture/encoding load, Wi-Fi quality, and browser decoder support.

## Endpoints

- `/` — full-screen TV player
- `/video.mp4?profile=480p15` — experimental H.264 fragmented MP4 endpoint (not used by the player)\n- `/video.mjpg?profile=480p15` — default MJPEG stream, 480p / 15 FPS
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
