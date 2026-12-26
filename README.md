# LocalCast

LocalCast streams your Windows desktop and system audio to a television over your private local network, using a browser fallback or an experimental native DLNA route.

## TV experience

- The intended browser playback path is **1080p / 60 FPS H.264**, delivered as fragmented MP4 through Media Source Extensions (MSE) when the TV browser supports it.
- FFmpeg probes the local encoder at runtime and prefers NVIDIA NVENC H.264 hardware encoding; it falls back to low-latency CPU H.264 if NVENC is unavailable.
- The browser player attempts 1080p60 first. If MSE/H.264 is unsupported, it explicitly falls back to the MJPEG compatibility path at 480p15 and reports that fallback in the player.
- Older TV browsers may block audible autoplay. If that happens, select **Start sound** once with the TV remote.
- Captures the entire Windows desktop, scales without cropping, and preserves aspect ratio with letterboxing where needed.
- Browser playback uses one fragmented-MP4 Media Source Extensions stream containing H.264 video and AAC system audio, so the TV decodes synchronized audio/video through a single media element.
- The **Start sound** control unmutes that combined stream after the TV remote supplies a user gesture. The audio output selector restarts the combined capture using the selected Windows playback device.
- Reconnect restarts the streams. Fullscreen is requested automatically where supported.

## Panasonic Audio Video Sharing (DLNA)

LocalCast also advertises itself as a UPnP/DLNA media server on the local network. On the TV, enable **Settings → System → More → Audio Video Sharing**, then open **Sources → Audio Video Sharing**. Select **LocalCast Desktop Stream**, then open **Live Desktop + Audio**. This route uses one H.264 Baseline + AAC MPEG-TS stream rather than separate MJPEG and MP3 browser streams.

The live item is intentionally exposed as a continuous HTTP media resource. Some DLNA televisions only accept finite files from a media server, so live playback compatibility is not guaranteed until tested on the actual TV. If the item appears but does not start, or starts and stops, use the browser player as a fallback and report the TV's exact behavior.

DLNA discovery uses UDP multicast port 1900; media playback uses the configured LocalCast HTTP port (8765 by default). Allow LocalCast/Python through Windows Firewall on your **Private** network for both UDP 1900 and TCP 8765. Keep the PC and TV on the same non-guest LAN.

## Requirements and setup

Windows 10/11, Python 3.11+, FFmpeg with `gdigrab` and `libmp3lame`, and PC/TV on the same LAN. LocalCast uses the `soundcard` Python package for native Windows WASAPI loopback capture; FFmpeg only encodes the captured PCM as MP3. Install FFmpeg from [ffmpeg.org](https://ffmpeg.org/download.html) and add it to PATH.

Run `install.bat`, then `start-localcast.bat`, and open the printed LAN URL on the TV. If autoplay is blocked, select **Start sound** once. Allow Windows Firewall access on **Private networks only**.

## Audio troubleshooting

LocalCast lists the Windows playback/render devices in the TV player’s **Audio output** selector. Choose the PC speakers, HDMI output, TV audio device, or another available Windows output; changing the selection restarts audio capture using that device. The default Windows output is preselected. Capture uses native WASAPI loopback, then encodes it as MP3. Windows must be actively playing through the selected output. You can also set `audio.device` in `localcast/config.json` to a device name as the startup default. Audio is MP3 at 192 kbps / 48 kHz. If capture cannot start, the server returns an HTTP error and logs the cause instead of silently serving an empty stream. Some older TV browsers may not support continuous MP3 streams reliably.

## Video performance and compatibility

The default target is 1920×1080 at 60 FPS using H.264 at a controlled 12 Mbps video bitrate. The server probes whether FFmpeg can actually use the NVIDIA NVENC hardware encoder, then selects NVENC for low-latency encoding or falls back to libx264 if the probe fails. NVENC is preferred on systems such as a GTX 1650 because real-time 1080p60 CPU encoding can be unnecessarily expensive. Encoder availability and GPU/driver initialization are checked by a one-frame runtime probe; logs state which encoder was selected.

The browser path uses fragmented MP4 over HTTP and Media Source Extensions. One FFmpeg process receives desktop capture and WASAPI loopback PCM, encodes H.264 + AAC, and muxes both tracks into the same fMP4 timeline. Changing quality or the selected audio output restarts this combined session; the browser no longer needs to run a second MP3 playback pipeline. Browser MediaSource sessions are generation-guarded so delayed events from a previous quality cannot take over the new stream, and old buffered video is trimmed to keep memory bounded. The live path also applies backpressure at the browser: pending MSE append data is capped at 512 KiB, and FFmpeg input queues are limited to eight packets per capture input rather than allowing hundreds of packets to accumulate. This is intended to prevent a slow TV decoder from turning a live stream into an increasingly delayed backlog. It does not guarantee 60 displayed FPS; actual playback still needs to be checked on the TV. The browser player has no separate audio control: tap the video once on the TV to satisfy browser autoplay policy and unmute the AAC track already carried in the combined stream. The TV browser must support MSE with H.264 Baseline at the selected profile/level. If it does not, LocalCast falls back to the legacy MJPEG compatibility stream at 480p15; this fallback is deliberately not presented as equivalent quality. The TV's actual browser support must be confirmed on the television itself.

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
- `/audio-devices` — available Windows playback devices (JSON)
- `/audio.mp3?device=DEVICE_NAME` — system audio from the selected playback device
- `/health` — health response

## Security

The default listener is `0.0.0.0:8765`, accessible on the LAN. No authentication or TLS is provided; use only on a trusted private network. Set host to `127.0.0.1` to disable LAN access.

## Tests

Run `py -m unittest discover -s tests -v`. GitHub Actions runs on Windows with Python 3.11, 3.12, and 3.13. CI does not replace real FFmpeg capture or Panasonic TV playback tests.
