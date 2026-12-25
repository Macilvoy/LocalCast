# LocalCast

LocalCast streams your Windows desktop and system audio to a television over your private local network, using a browser fallback or an experimental native DLNA route.

## TV experience

- The intended browser playback path is **1080p / 60 FPS H.264**, delivered as fragmented MP4 through Media Source Extensions (MSE) when the TV browser supports it.
- FFmpeg probes the local encoder at runtime and prefers NVIDIA NVENC H.264 hardware encoding; it falls back to low-latency CPU H.264 if NVENC is unavailable.
- The browser player attempts 1080p60 first. If MSE/H.264 is unsupported, it explicitly falls back to the MJPEG compatibility path at 480p15 and reports that fallback in the player.
- Audio is enabled after the first interaction with the player; the stream itself starts muted for autoplay compatibility.
- Captures the entire Windows desktop, scales without cropping, and preserves aspect ratio with letterboxing where needed.
- Browser playback uses one fragmented-MP4 Media Source Extensions stream containing H.264 video and AAC system audio, so the TV decodes synchronized audio/video through a single media element.
- The first interaction unmutes the combined stream.
- Reconnect restarts the streams. Fullscreen is requested automatically where supported.

## Panasonic Audio Video Sharing (DLNA)

LocalCast also advertises itself as a UPnP/DLNA media server on the local network. On the TV, enable **Settings → System → More → Audio Video Sharing**, then open **Sources → Audio Video Sharing**. Select **LocalCast Desktop Stream**, then open **Live Desktop + Audio**. This route uses one H.264 Baseline + AAC MPEG-TS stream rather than separate MJPEG and MP3 browser streams.

The live item is intentionally exposed as a continuous HTTP media resource. Some DLNA televisions only accept finite files from a media server, so live playback compatibility is not guaranteed until tested on the actual TV. If the item appears but does not start, or starts and stops, use the browser player as a fallback and report the TV's exact behavior.

DLNA discovery uses UDP multicast port 1900; media playback uses the configured LocalCast HTTP port (8765 by default). Allow LocalCast/Python through Windows Firewall on your **Private** network for both UDP 1900 and TCP 8765. Keep the PC and TV on the same non-guest LAN.

## Requirements and setup

Windows 10/11, Python 3.11+, FFmpeg with `gdigrab` and `libmp3lame`, and PC/TV on the same LAN. LocalCast uses the `soundcard` Python package for native Windows WASAPI loopback capture; FFmpeg only encodes the captured PCM as MP3. Install FFmpeg from [ffmpeg.org](https://ffmpeg.org/download.html) and add it to PATH.

Run `install.bat`, then `start-localcast.bat`, and open the printed LAN URL on the TV. Allow Windows Firewall access on **Private networks only**.

## Audio troubleshooting

LocalCast captures the current Windows default playback device using native WASAPI loopback and encodes synchronized AAC audio in the combined H.264/AAC browser stream. Windows must be actively playing through the selected output. If capture cannot start, the server logs the cause instead of silently serving an empty stream.

## Video performance and compatibility

The default target is 1920×1080 at 60 FPS using H.264 at a controlled 12 Mbps video bitrate. The server probes whether FFmpeg can actually use the NVIDIA NVENC hardware encoder, then selects NVENC for low-latency encoding or falls back to libx264 if the probe fails. NVENC is preferred on systems such as a GTX 1650 because real-time 1080p60 CPU encoding can be unnecessarily expensive. Encoder availability and GPU/driver initialization are checked by a one-frame runtime probe; logs state which encoder was selected.

The browser path uses fragmented MP4 over HTTP and Media Source Extensions. One FFmpeg process receives desktop capture and WASAPI loopback PCM, encodes H.264 + AAC, and muxes both tracks into the same fMP4 timeline. Changing quality restarts this combined session; the browser no longer needs to run a second MP3 playback pipeline. Browser MediaSource sessions are generation-guarded. The fetch reader applies backpressure: it waits for each append and pauses network reads whenever more than about 1.25 seconds of media is buffered ahead, preventing an unbounded JavaScript queue and allowing TCP backpressure to reach FFmpeg. Old decoded media is trimmed behind the playhead. The browser stream uses 200 ms MP4 fragments and a one-second keyframe interval to reduce startup and recovery delay. The TV browser must support MSE with H.264 Baseline at the selected profile/level. If it does not, LocalCast falls back to the legacy MJPEG compatibility stream at 480p15; this fallback is deliberately not presented as equivalent quality. The TV's actual browser support must be confirmed on the television itself.

The DLNA live item also emits H.264/AAC MPEG-TS, defaulting to 1080p60. DLNA playback remains dependent on the TV accepting a live, indefinite HTTP resource. Cloudflare Tunnel is not the recommended video transport: use the direct private LAN address for the TV so the stream avoids an Internet relay. Keep the PC and TV on the same non-guest network and allow TCP 8765 plus UDP 1900 through Windows Firewall.

The H.264 target is a product target, not a guarantee of 60 displayed frames per second: capture throughput, GPU driver/encoder support, LAN quality, TV decoder capability, and browser implementation all affect actual playback. The TX-32JSW354 manual's H.264 USB playback specification does not by itself prove live browser or DLNA support.

## WebRTC compatibility and loopback test

Open `http://PC-LAN-IP:8765/webrtc-test` on the TV to compare VP8 and H.264 decoding using a generated moving 640×360 test pattern. Select one codec per run; the page restricts the browser offer to that codec and reports inbound packets, decoded frames, decoder implementation, and sender-side source/encoder counters from `/webrtc/stats`. A valid pass requires the TV's decoded-frame count to increase and the moving pattern to be visible; packet reception alone is not success. The test uses direct LAN ICE candidates (no cloud relay or STUN service). It remains a codec/decoder diagnostic, not the desktop capture path or a capture-to-display latency measurement. The existing MSE desktop player remains the default until a real receiver path is validated.

The test requires `aiortc` (installed with the project dependencies). The WebRTC peer service runs on a dedicated asyncio thread and closes active peers when LocalCast shuts down. WebRTC is currently video-only; system audio is not yet sent over this path.

## Endpoints

- `/webrtc-test` — real WebRTC loopback test with a generated video track\n- `/webrtc/offer` — local SDP offer/answer endpoint used by the test page
- `/webrtc/stats?peer_id=...` — sender-side source-frame and encoder counters for an active diagnostic session\n- `/` — full-screen TV player; starts with H.264 1080p60 via Media Source Extensions when supported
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


## Low-latency playback

The browser player bounds its Media Source Extensions buffer and periodically corrects playback toward the newest buffered frame when decoder lag builds up. FFmpeg uses a deliberately small desktop capture queue to reduce stale-frame accumulation when a client temporarily falls behind. The 1080p60 profile remains available; lower profiles are optional bandwidth/decoder-load choices.
