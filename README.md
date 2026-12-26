# LocalCast

LocalCast streams your Windows desktop and system audio to a television over your private local network, using a browser fallback or an experimental native DLNA route.

## TV experience

- The intended browser playback path is **1080p / 60 FPS H.264**, delivered as fragmented MP4 through Media Source Extensions (MSE) when the TV browser supports it.
- FFmpeg probes the local encoder at runtime and prefers NVIDIA NVENC H.264 hardware encoding; it falls back to low-latency CPU H.264 if NVENC is unavailable.
- The browser player attempts 1080p60 first. If MSE/H.264 is unsupported, it explicitly falls back to the MJPEG compatibility path at 480p15 and reports that fallback in the player.
- The stream starts muted to satisfy browser autoplay rules; tap the video once to enable system audio.
- Captures the entire Windows desktop, scales without cropping, and preserves aspect ratio with letterboxing where needed.
- Browser playback uses one fragmented-MP4 Media Source Extensions stream containing H.264 video and AAC system audio, so the TV decodes synchronized audio/video through a single media element.
- A tap on the video unmutes the AAC track already carried in the combined stream; there is no separate audio stream or output selector.
- Reconnect restarts the streams. Fullscreen is requested automatically where supported.

## Multiple browser viewers

The browser `/av.mp4` endpoint shares one live desktop/audio capture between connected viewers. A PC browser and a phone (or another browser on the LAN) can watch the same H.264/AAC stream concurrently without launching competing FFmpeg encoders. The first viewer starts capture; additional viewers join the active profile and audio device. A request for a different profile or audio device receives HTTP 409 until the current viewers disconnect.

The server caches the fragmented-MP4 initialization segment and delivers it before complete media fragments to late joiners. Each viewer has an independent bounded queue. A client that cannot consume the live stream quickly enough is disconnected without back-pressuring the shared encoder or slowing other viewers. When the final viewer disconnects, the shared capture is stopped. The default 1080p60 profile, 12 Mbps target bitrate, H.264/AAC codecs, and single synchronized A/V timeline are unchanged.

This fan-out applies to browser playback through `/av.mp4`. The experimental DLNA MPEG-TS route remains a separate capture path and should not be started concurrently with browser playback.

## RTSP output for a laptop connected to the TV

LocalCast can publish the same desktop + system-audio capture as an RTSP stream. Use this when the TV is connected to a laptop over HDMI: LocalCast PC → LAN RTSP → laptop/VLC → HDMI → TV. The TV does not need RTSP support.

1. Run `powershell -ExecutionPolicy Bypass -File .\install-mediamtx.ps1` once from the LocalCast folder. It downloads the latest Windows x64 MediaMTX release into `tools/mediamtx`.
2. Start LocalCast and open its dashboard on the PC.
3. Press **Start RTSP**. The dashboard displays the LAN RTSP address; use **Copy URL** if needed.
4. On the laptop, open VLC → **Media → Open Network Stream**, paste the address (normally `rtsp://PC-LAN-IP:8554/live`), and play.
5. Connect the laptop to the TV using HDMI and select that HDMI input on the TV.

RTSP uses the existing H.264 video + AAC system-audio capture. LocalCast remuxes the captured MPEG-TS to RTSP without re-encoding, preserving the selected resolution and frame rate. The default is 1080p60, with the same NVENC-first H.264 encoder selection as the browser stream. The publisher sends to MediaMTX over TCP. The server accepts UDP media (lower overhead on a clean LAN) and TCP interleaved media as a fallback. In VLC, start with **Tools → Preferences → Input/Codecs → Network caching (ms) = 150**; increase it if playback stutters, or force RTSP-over-TCP in VLC if UDP is unreliable.

RTSP, browser A/V, and DLNA A/V capture are mutually exclusive because each uses the desktop and WASAPI loopback devices. Stop the active output before starting another. Press **Stop RTSP** in the dashboard when finished. LocalCast also stops MediaMTX and FFmpeg when it exits.

MediaMTX is a separate RTSP server executable. The installer places it under `tools/mediamtx`; no Python package is required. Allow LocalCast/MediaMTX through Windows Firewall on your **Private** network for TCP 8554 and UDP 8000–8001 (RTP/RTCP media). TCP 8554 also carries interleaved media when VLC uses TCP. Keep the PC and laptop on the same trusted LAN. The dashboard is still served on TCP 8765. RTSP has no authentication configured, so use it only on a trusted private LAN.

## Panasonic Audio Video Sharing (DLNA)

LocalCast also advertises itself as a UPnP/DLNA media server on the local network. On the TV, enable **Settings → System → More → Audio Video Sharing**, then open **Sources → Audio Video Sharing**. Select **LocalCast Desktop Stream**, then open **Live Desktop + Audio**. This route uses one H.264 Baseline + AAC MPEG-TS stream.

The live item is intentionally exposed as a continuous HTTP media resource. Some DLNA televisions only accept finite files from a media server, so live playback compatibility is not guaranteed until tested on the actual TV. If the item appears but does not start, or starts and stops, use the browser player as a fallback and report the TV's exact behavior.

DLNA discovery uses UDP multicast port 1900; media playback uses the configured LocalCast HTTP port (8765 by default). Allow LocalCast/Python through Windows Firewall on your **Private** network for both UDP 1900 and TCP 8765. Keep the PC and TV on the same non-guest LAN.

## Requirements and setup

Windows 10/11, Python 3.11+, FFmpeg with `gdigrab` and AAC encoding support, and PC/TV on the same LAN. LocalCast uses the `soundcard` Python package for native Windows WASAPI loopback capture. Install FFmpeg from [ffmpeg.org](https://ffmpeg.org/download.html) and add it to PATH.

Run `install.bat`, then `start-localcast.bat`, and open the printed LAN URL on the TV. Tap the video once if the browser blocks audible playback. Allow Windows Firewall access on **Private networks only**.

## Audio capture

LocalCast captures the Windows playback/render device configured by `audio.device` in `localcast/config.json` through native WASAPI loopback. AAC audio is carried in the same fragmented-MP4 stream as H.264 video at 48 kHz. Windows must be actively playing through the selected output.

## Video performance and compatibility

The default target is 1920×1080 at 60 FPS using H.264 at a controlled 12 Mbps video bitrate. The server probes whether FFmpeg can actually use the NVIDIA NVENC hardware encoder, then selects NVENC for low-latency encoding or falls back to libx264 if the probe fails. NVENC is preferred on systems such as a GTX 1650 because real-time 1080p60 CPU encoding can be unnecessarily expensive. Encoder availability and GPU/driver initialization are checked by a one-frame runtime probe; logs state which encoder was selected.

The browser path uses fragmented MP4 over HTTP and Media Source Extensions. One FFmpeg process receives desktop capture and WASAPI loopback PCM, encodes H.264 + AAC, and muxes both tracks into the same fMP4 timeline. WASAPI capture runs independently from the FFmpeg stdin writer through a bounded queue: brief pipe delays cannot block real-time audio reads, and stale queued audio is discarded rather than allowing latency to grow without limit. The recorder uses a larger OS buffer than each read request. The browser serializes SourceBuffer appends without pausing HTTP reads based on the playback buffer depth. If the player accumulates more than three seconds of buffered media, it seeks toward the live edge and trims already-played media. This avoids deliberately stalling the live HTTP response while the browser waits for its playhead. FFmpeg uses 512-packet desktop and audio input queues and a 100 ms muxer interleave limit; player-side live-edge recovery avoids a growing playback delay. Actual displayed frame rate still depends on capture, encoding, network and decoder capacity. Decoder errors are reported and retried rather than silently switching to a low-quality silent stream. The player uses one media element for H.264 video and AAC audio; tap the video once to satisfy browser autoplay policy and unmute it. The TV browser must support MSE with H.264 Baseline and AAC at the selected profile/level. The MJPEG compatibility endpoint remains available for manual diagnostics but is not treated as equivalent to 1080p60.

The DLNA live item also emits H.264/AAC MPEG-TS, defaulting to 1080p60. DLNA playback remains dependent on the TV accepting a live, indefinite HTTP resource. Cloudflare Tunnel is not the recommended video transport: use the direct private LAN address for the TV so the stream avoids an Internet relay. Keep the PC and TV on the same non-guest network and allow TCP 8765 plus UDP 1900 through Windows Firewall.

The H.264 target is a product target, not a guarantee of 60 displayed frames per second: capture throughput, GPU driver/encoder support, LAN quality, TV decoder capability, and browser implementation all affect actual playback. The TX-32JSW354 manual's H.264 USB playback specification does not by itself prove live browser or DLNA support.

## Endpoints

- `/` — full-screen TV player; starts with H.264 1080p60 via Media Source Extensions when supported
- `/av.mp4?profile=1080p60&device=DEVICE_NAME` — primary combined H.264 + AAC fragmented-MP4 browser stream, 1080p / 60 FPS
- `/video.mp4?profile=1080p60` — video-only H.264 fragmented-MP4 diagnostic stream, 1080p / 60 FPS
- `/video.mp4?profile=720p60` — H.264 fragmented-MP4 stream, 720p / 60 FPS
- `/video.mp4?profile=480p24` — H.264 fragmented-MP4 stream, 480p / 24 FPS
- `/video.mjpg?profile=480p15` — compatibility MJPEG stream, 480p / 15 FPS
- `/dlna/live.ts` — H.264/AAC MPEG-TS stream for DLNA players (default 1080p60)
- `GET /rtsp/status` — RTSP publisher state and the LAN URL
- `POST /rtsp/start?profile=1080p60` — start RTSP output (same capture profiles as the browser player)
- `POST /rtsp/stop` — stop RTSP output and release the desktop/audio capture
- `/audio-devices` — available Windows playback devices (JSON)
- `/audio.mp3?device=DEVICE_NAME` — system audio from the selected playback device
- `/health` — health response

## Security

The default listener is `0.0.0.0:8765`, accessible on the LAN. No authentication or TLS is provided; use only on a trusted private network. Set host to `127.0.0.1` to disable LAN access.

## Tests

Run `py -m unittest discover -s tests -v`. GitHub Actions runs on Windows with Python 3.11, 3.12, and 3.13. CI does not replace real FFmpeg capture or Panasonic TV playback tests.
