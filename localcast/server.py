from __future__ import annotations

import argparse
import ctypes
import json
import logging
import shutil
import socket
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

PACKAGE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG = PACKAGE_DIR / "config.json"
WEB_PAGE = PACKAGE_DIR / "web" / "index.html"
LOG = logging.getLogger("localcast")


@contextmanager
def _com_apartment():
    """Initialize COM on the current thread for Windows audio device access."""
    if __import__("os").name != "nt":
        yield
        return
    ole32 = ctypes.WinDLL("ole32")
    ole32.CoInitializeEx.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoUninitialize.argtypes = ()
    ole32.CoUninitialize.restype = None
    result = int(ole32.CoInitializeEx(None, 0))  # COINIT_MULTITHREADED
    unsigned = ctypes.c_uint32(result).value
    changed_mode = unsigned == 0x80010106  # RPC_E_CHANGED_MODE: already initialized by caller
    if result < 0 and not changed_mode:
        raise OSError(f"Windows COM initialization failed: 0x{unsigned:08X}")
    try:
        yield
    finally:
        if not changed_mode:
            ole32.CoUninitialize()


def load_config(path: Path = DEFAULT_CONFIG) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        config = json.load(handle)
    required = ("host", "port", "video", "audio")
    missing = [key for key in required if key not in config]
    if missing:
        raise ValueError("Missing configuration keys: " + ", ".join(missing))
    return config


def local_addresses() -> list[str]:
    found: set[str] = set()
    try:
        for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            address = item[4][0]
            if not address.startswith("127."):
                found.add(address)
    except OSError:
        pass
    return sorted(found)


def preferred_local_address() -> str | None:
    """Choose the interface Windows routes multicast discovery through."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("239.255.255.250", 1900))
        address = probe.getsockname()[0]
        if address and not address.startswith("127."):
            return address
    except OSError:
        pass
    finally:
        probe.close()
    addresses = local_addresses()
    return addresses[0] if addresses else None


class StreamProcesses:
    """Manages FFmpeg capture processes and the single shared desktop/audio session."""

    def __init__(self, config: dict[str, Any]):
        self.config = config
        self.ffmpeg = str(config.get("ffmpeg", "ffmpeg"))
        self._h264_encoder_cache: str | None = None
        self._av_session_lock = threading.Lock()
        self._capture_guard = threading.Lock()
        self._process_lock = threading.Lock()
        self._active_processes: dict[int, subprocess.Popen] = {}
        from .fanout import SharedAvStream
        self._av_fanout = SharedAvStream(
            lambda profile, device: self.av_stream(profile, device, container="mp4")
        )

    def subscribe_av_stream(self, profile: str, device_name: str | None = None):
        """Subscribe a browser to the single shared H.264/AAC fragmented-MP4 capture."""
        from .fanout import StreamBusyError
        with self._capture_guard:
            if self._av_session_lock.locked():
                raise StreamBusyError("The DLNA A/V capture is active. Disconnect it before starting browser playback.")
            effective_device = device_name if device_name is not None else self.config["audio"].get("device", "default")
            return self._av_fanout.subscribe(profile, effective_device)

    def stop_av_fanout(self) -> None:
        self._av_fanout.stop()

    def acquire_av_session(self, timeout: float = 0.0) -> bool:
        """Reserve the separate DLNA capture only when browser fan-out is inactive."""
        with self._capture_guard:
            if self._av_fanout.is_active:
                return False
            if timeout <= 0:
                return self._av_session_lock.acquire(blocking=False)
            return self._av_session_lock.acquire(timeout=timeout)

    def release_av_session(self) -> None:
        if self._av_session_lock.locked():
            self._av_session_lock.release()

    def stop_all(self) -> None:
        """Terminate shared streaming and any FFmpeg children on server shutdown."""
        self.stop_av_fanout()
        with self._process_lock:
            processes = list(self._active_processes.values())
        for process in processes:
            try:
                if process.poll() is None:
                    try:
                        process.terminate()
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=2)
            except OSError:
                LOG.exception("Unable to stop FFmpeg process %s", process.pid)
            finally:
                with self._process_lock:
                    self._active_processes.pop(process.pid, None)

    def h264_encoder(self) -> str:
        """Prefer NVENC, but verify this FFmpeg build and GPU can encode."""
        configured = str(self.config.get("video", {}).get("h264_encoder", "auto")).casefold()
        if configured in ("h264_nvenc", "libx264"):
            return configured
        if self._h264_encoder_cache is not None:
            return self._h264_encoder_cache
        self.check_ffmpeg()
        probe = [
            self.ffmpeg, "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=black:s=64x64:r=1",
            "-frames:v", "1", "-an", "-c:v", "h264_nvenc", "-f", "null", "-",
        ]
        try:
            result = subprocess.run(probe, capture_output=True, text=True, timeout=15, check=False)
            self._h264_encoder_cache = "h264_nvenc" if result.returncode == 0 else "libx264"
            if self._h264_encoder_cache == "libx264":
                detail = (result.stderr or "").strip().splitlines()
                LOG.warning("NVENC probe failed; using CPU H.264 fallback: %s", detail[-1] if detail else "encoder unavailable")
            else:
                LOG.info("NVENC H.264 hardware encoder is available")
        except (OSError, subprocess.TimeoutExpired) as exc:
            LOG.warning("NVENC probe failed; using CPU H.264 fallback: %s", exc)
            self._h264_encoder_cache = "libx264"
        return self._h264_encoder_cache

    def h264_video_args(self, bitrate: str, fps: int) -> list[str]:
        """Return low-latency H.264 arguments, preferring NVIDIA NVENC."""
        encoder = self.h264_encoder()
        buffer_k = str(max(100, int(bitrate.rstrip("k")) // max(1, fps))) + "k"
        if encoder == "h264_nvenc":
            return [
                "-c:v", "h264_nvenc", "-preset", "p1", "-tune", "ull",
                "-rc", "cbr", "-b:v", bitrate, "-maxrate", bitrate,
                "-bufsize", buffer_k, "-bf", "0",
            ]
        return [
            "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
            "-b:v", bitrate, "-maxrate", bitrate, "-bufsize", buffer_k, "-bf", "0",
        ]

    def check_ffmpeg(self) -> None:
        if shutil.which(self.ffmpeg) is None and not Path(self.ffmpeg).is_file():
            raise RuntimeError(
                "FFmpeg was not found. Install FFmpeg and add ffmpeg.exe to PATH, "
                "or set its full path in localcast/config.json."
            )

    def video_command(self, profile: str = "480p15") -> list[str]:
        profiles = self.config.get("video_profiles", {})
        if profile not in profiles:
            raise ValueError(f"Unknown video profile: {profile}")
        video = dict(self.config["video"])
        video.update(profiles.get(profile, {}))
        return [
            self.ffmpeg, "-hide_banner", "-loglevel", "error",
            "-f", "gdigrab", "-draw_mouse", "1", "-framerate", str(int(video["fps"])),
            "-i", "desktop",
            "-vf", (
                f'scale={int(video["width"])}:{int(video["height"])}:'
                "force_original_aspect_ratio=decrease,"
                f'pad={int(video["width"])}:{int(video["height"])}:(ow-iw)/2:(oh-ih)/2'
            ),
            "-an", "-c:v", "mjpeg", "-q:v", str(int(video["jpeg_quality"])),
            "-threads", "0", "-flush_packets", "1",
            "-f", "image2pipe", "pipe:1",
        ]

    def h264_command(self, profile: str = "1080p60") -> list[str]:
        """Build a low-latency H.264 fragmented-MP4 command for browser MSE."""
        profiles = self.config.get("video_profiles", {})
        if profile not in profiles:
            raise ValueError(f"Unknown video profile: {profile}")
        video = dict(self.config["video"])
        video.update(profiles[profile])
        width, height, fps = int(video["width"]), int(video["height"]), int(video["fps"])
        bitrate = str(video.get("bitrate", "2500k" if width <= 854 else "6000k" if width <= 1280 else "12000k"))
        return [
            self.ffmpeg, "-hide_banner", "-loglevel", "warning",
            "-f", "gdigrab", "-draw_mouse", "1", "-framerate", str(fps), "-i", "desktop",
            "-an", "-vf",
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,format=yuv420p",
            *self.h264_video_args(bitrate, fps),
            "-profile:v", "baseline", "-level:v", "4.2",
            "-g", str(fps * 2), "-keyint_min", str(fps * 2),
            "-pix_fmt", "yuv420p", "-threads", "0",
            "-movflags", "frag_keyframe+empty_moov+default_base_moof",
            "-frag_duration", "500000", "-f", "mp4", "pipe:1",
        ]


    def av_command(self, profile: str = "1080p60", gop_seconds: int = 2) -> list[str]:
        """Encode desktop video and WASAPI loopback audio into one MPEG-TS stream."""
        profiles = self.config.get("video_profiles", {})
        if profile not in profiles:
            raise ValueError(f"Unknown video profile: {profile}")
        video = dict(self.config["video"])
        video.update(profiles[profile])
        width, height, fps = int(video["width"]), int(video["height"]), int(video["fps"])
        bitrate = str(video.get("bitrate", "2500k" if width <= 854 else "6000k" if width <= 1280 else "12000k"))
        sample_rate = int(self.config["audio"]["sample_rate"])
        return [
            self.ffmpeg, "-hide_banner", "-loglevel", "warning",
            "-thread_queue_size", "512", "-f", "gdigrab", "-draw_mouse", "1",
            "-framerate", str(fps), "-i", "desktop",
            "-thread_queue_size", "512", "-f", "f32le", "-ar", str(sample_rate),
            "-ac", "2", "-i", "pipe:0",
            "-map", "0:v:0", "-map", "1:a:0",
            "-vf", f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,format=yuv420p",
            *self.h264_video_args(bitrate, fps),
            "-profile:v", "baseline", "-level:v", "4.2", "-pix_fmt", "yuv420p",
            "-g", str(fps * max(1, int(gop_seconds))), "-keyint_min", str(fps * max(1, int(gop_seconds))),
            "-c:a", "aac", "-b:a", "128k", "-ar", str(sample_rate), "-ac", "2",
            "-mpegts_flags", "+resend_headers", "-muxdelay", "0", "-muxpreload", "0",
            "-flush_packets", "1", "-f", "mpegts", "pipe:1",
        ]

    def av_mp4_command(self, profile: str = "1080p60") -> list[str]:
        """Mux desktop H.264 and loopback AAC into fragmented MP4 for browser MSE."""
        profiles = self.config.get("video_profiles", {})
        if profile not in profiles:
            raise ValueError(f"Unknown video profile: {profile}")
        video = dict(self.config["video"])
        video.update(profiles[profile])
        width, height, fps = int(video["width"]), int(video["height"]), int(video["fps"])
        bitrate = str(video.get("bitrate", "2500k" if width <= 854 else "6000k" if width <= 1280 else "12000k"))
        sample_rate = int(self.config["audio"]["sample_rate"])
        return [
            self.ffmpeg, "-hide_banner", "-loglevel", "warning",
            "-thread_queue_size", "512", "-f", "gdigrab", "-draw_mouse", "1",
            "-framerate", str(fps), "-i", "desktop",
            "-thread_queue_size", "512", "-f", "f32le", "-ar", str(sample_rate),
            "-ac", "2", "-i", "pipe:0",
            "-map", "0:v:0", "-map", "1:a:0",
            "-vf", f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,format=yuv420p",
            *self.h264_video_args(bitrate, fps),
            "-profile:v", "baseline", "-level:v", "4.2", "-pix_fmt", "yuv420p",
            "-g", str(fps * 2), "-keyint_min", str(fps * 2),
            "-c:a", "aac", "-b:a", "128k", "-ar", str(sample_rate), "-ac", "2",
            "-max_interleave_delta", "100000", "-avoid_negative_ts", "make_zero",
            "-movflags", "frag_keyframe+empty_moov+default_base_moof",
            "-frag_duration", "500000", "-flush_packets", "1",
            "-f", "mp4", "pipe:1",
        ]

    def av_stream(self, profile: str = "1080p60", device_name: str | None = None, container: str = "mpegts", gop_seconds: int = 2):
        """Capture desktop plus WASAPI loopback and mux H.264/AAC into MPEG-TS or fragmented MP4."""
        import soundcard as sc
        sample_rate = int(self.config["audio"]["sample_rate"])
        requested = str(device_name if device_name is not None else self.config["audio"].get("device", "default"))
        # HTTP requests run on worker threads that may not have COM initialized.
        # Initialize COM for device enumeration and loopback endpoint creation;
        # the recorder thread initializes its own apartment below.
        with _com_apartment():
            speakers = sc.all_speakers()
            speaker = sc.default_speaker() if requested.casefold() == "default" else next(
                (item for item in speakers if item.name == requested), None
            )
            if speaker is None:
                raise RuntimeError(f'Playback device "{requested}" was not found.')
            # soundcard device properties are resolved lazily through COM.
            # Preserve the name while this request thread's COM apartment is active.
            speaker_name = speaker.name
            loopback = sc.get_microphone(id=speaker_name, include_loopback=True)
        self.check_ffmpeg()
        if container not in ("mpegts", "mp4"):
            raise ValueError(f"Unsupported A/V container: {container}")
        command = self.av_mp4_command(profile) if container == "mp4" else self.av_command(profile, gop_seconds=gop_seconds)
        process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, bufsize=0,
        )
        assert process.stdin is not None and process.stdout is not None and process.stderr is not None
        with self._process_lock:
            self._active_processes[process.pid] = process

        def drain_errors():
            for raw_line in iter(process.stderr.readline, b""):
                line = raw_line.decode("utf-8", errors="replace").strip()
                if line:
                    LOG.warning("FFmpeg A/V encoder: %s", line)

        # Keep WASAPI reads independent from FFmpeg pipe writes. A blocked pipe
        # must not prevent the loopback client from draining its real-time buffer.
        import queue
        audio_queue: queue.Queue[Any] = queue.Queue(maxsize=8)
        capture_finished = threading.Event()
        stop_capture = threading.Event()
        dropped_audio_frames = 0

        def capture_pcm():
            nonlocal dropped_audio_frames
            try:
                with _com_apartment():
                    # SoundCard recommends a larger OS buffer than each record()
                    # request; read 4096-frame chunks from a 16384-frame buffer.
                    with loopback.recorder(samplerate=sample_rate, channels=2, blocksize=16384) as recorder:
                        while process.poll() is None and not stop_capture.is_set():
                            samples = recorder.record(numframes=4096)
                            if samples is None or not len(samples):
                                continue
                            try:
                                audio_queue.put_nowait(samples)
                            except queue.Full:
                                # Preserve live sync instead of building an
                                # ever-growing audio delay behind a slow pipe.
                                try:
                                    stale = audio_queue.get_nowait()
                                    dropped_audio_frames += len(stale)
                                except queue.Empty:
                                    pass
                                try:
                                    audio_queue.put_nowait(samples)
                                except queue.Full:
                                    dropped_audio_frames += len(samples)
            except Exception:
                if process.poll() is None and not stop_capture.is_set():
                    LOG.exception("WASAPI loopback capture failed")
            finally:
                capture_finished.set()
                if dropped_audio_frames:
                    LOG.warning(
                        "Dropped %d stale loopback audio frames to preserve live sync",
                        dropped_audio_frames,
                    )

        def write_pcm():
            try:
                while not capture_finished.is_set() or not audio_queue.empty():
                    if process.poll() is not None:
                        break
                    try:
                        samples = audio_queue.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    payload = memoryview(samples.astype("float32", copy=False).tobytes())
                    while payload:
                        written = process.stdin.write(payload)
                        if written is None or written <= 0:
                            raise BrokenPipeError("FFmpeg audio pipe accepted no data")
                        payload = payload[written:]
            except (BrokenPipeError, OSError):
                if process.poll() is None:
                    LOG.exception("A/V audio input pipe failed")
                stop_capture.set()
            finally:
                try:
                    process.stdin.close()
                except OSError:
                    pass

        errors = threading.Thread(target=drain_errors, name="localcast-av-errors", daemon=True)
        capture = threading.Thread(target=capture_pcm, name="localcast-av-capture", daemon=True)
        audio_writer = threading.Thread(target=write_pcm, name="localcast-av-writer", daemon=True)
        errors.start()
        capture.start()
        audio_writer.start()
        LOG.info("Started combined H.264/AAC %s capture (PID %s, audio device %s)", container, process.pid, speaker_name)
        stream_eof = False
        try:
            while True:
                chunk = process.stdout.read(16 * 1024)
                if not chunk:
                    stream_eof = True
                    break
                yield chunk
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)
            stop_capture.set()
            capture.join(timeout=2)
            audio_writer.join(timeout=2)
            errors.join(timeout=2)
            with self._process_lock:
                self._active_processes.pop(process.pid, None)
            if stream_eof:
                LOG.error("Combined A/V stream ended because FFmpeg closed stdout (exit code %s)", process.returncode)
            else:
                LOG.info("Combined A/V client disconnected; FFmpeg stopped (exit code %s)", process.returncode)
            LOG.info("Stopped combined A/V capture")

    def audio_command(self) -> list[str]:
        """Encode float PCM from the native WASAPI loopback capture into MP3.

        FFmpeg's upstream Windows input devices do not include a native WASAPI
        loopback input. soundcard opens the Windows render endpoint in loopback
        mode; FFmpeg is used only for MP3 encoding.
        """
        audio = self.config["audio"]
        return [
            self.ffmpeg, "-hide_banner", "-loglevel", "warning",
            "-f", "f32le", "-ar", str(int(audio["sample_rate"])), "-ac", "2",
            "-i", "pipe:0", "-vn", "-c:a", "libmp3lame",
            "-b:a", str(audio["bitrate"]), "-flush_packets", "1",
            "-write_xing", "0", "-id3v2_version", "0", "-f", "mp3", "pipe:1",
        ]

    def audio_devices(self) -> dict[str, Any]:
        """Return selectable Windows playback devices and the current default."""
        try:
            import soundcard as sc
        except ImportError as exc:
            raise RuntimeError("Audio device discovery requires the soundcard package. Run install.bat again.") from exc
        # HTTP request handlers run on worker threads; initialize COM for
        # soundcard's Media Foundation device enumeration on this thread.
        with _com_apartment():
            default = sc.default_speaker()
            speakers = sc.all_speakers()
            # soundcard resolves Media Foundation device names lazily. Read
            # every name before leaving this thread's COM apartment; otherwise
            # the property access can fail with CO_E_NOTINITIALIZED (0x800401F0).
            default_name = default.name if default else None
            device_entries = []
            for item in speakers:
                name = item.name
                device_entries.append({
                    "name": name,
                    "is_default": bool(default_name and name == default_name),
                })
        return {"default": default_name, "devices": device_entries}

    def audio_stream(self, device_name: str | None = None):
        """Capture audio without pre-initializing COM before soundcard imports."""
        yield from self._audio_stream(device_name)

    def _audio_stream(self, device_name: str | None = None):
        """Capture the actual Windows playback mix with WASAPI and encode MP3."""
        try:
            import soundcard as sc
        except ImportError as exc:
            raise RuntimeError(
                "System-audio capture dependency is missing. Run install.bat again "
                "or install the project with: python -m pip install -e ."
            ) from exc

        audio = self.config["audio"]
        sample_rate = int(audio["sample_rate"])
        requested_device = str(device_name if device_name is not None else audio.get("device", "default"))
        # Device discovery happens on an HTTP worker thread, so establish
        # its COM apartment before calling the Media Foundation backend.
        with _com_apartment():
            speakers = sc.all_speakers()
            if requested_device.casefold() == "default":
                speaker = sc.default_speaker()
            else:
                speaker = next((item for item in speakers if item.name == requested_device), None)
                if speaker is None:
                    names = ", ".join(item.name for item in speakers) or "(none found)"
                    raise RuntimeError(
                        f'Playback device "{requested_device}" was not found. '
                        f"Available output devices: {names}"
                    )
            if speaker is None:
                raise RuntimeError("Windows has no default playback device. Connect/select speakers first.")
            # Keep all lazy soundcard property access inside the COM apartment.
            speaker_name = speaker.name
            loopback = sc.get_microphone(id=speaker_name, include_loopback=True)
        command = self.audio_command()
        self.check_ffmpeg()
        process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, bufsize=0,
        )
        assert process.stdin is not None and process.stdout is not None and process.stderr is not None

        def drain_errors():
            for raw_line in iter(process.stderr.readline, b""):
                line = raw_line.decode("utf-8", errors="replace").strip()
                if line:
                    LOG.warning("FFmpeg audio encoder: %s", line)

        def capture_pcm():
            try:
                with _com_apartment():
                    # Larger reads reduce Python wakeups and help avoid WASAPI
                    # discontinuities when Windows briefly schedules other work.
                    with loopback.recorder(samplerate=sample_rate, channels=2, blocksize=4096) as recorder:
                        while process.poll() is None:
                            samples = recorder.record(numframes=4096)
                            if samples is None or len(samples) == 0:
                                continue
                            process.stdin.write(samples.astype("float32", copy=False).tobytes())
            except BrokenPipeError:
                # The HTTP client may have disconnected and the encoder is
                # being shut down by the stream generator. This is expected.
                if process.poll() is None:
                    LOG.warning("Audio encoder closed its input while capture was active")
            except OSError:
                if process.poll() is None:
                    LOG.exception("Audio encoder input pipe failed")
            except Exception:
                LOG.exception("Windows WASAPI loopback capture failed")
            finally:
                try:
                    process.stdin.close()
                except OSError:
                    pass

        error_thread = threading.Thread(target=drain_errors, name="localcast-audio-errors", daemon=True)
        capture_thread = threading.Thread(target=capture_pcm, name="localcast-wasapi-loopback", daemon=True)
        error_thread.start()
        capture_thread.start()
        LOG.info("Started WASAPI loopback capture from %s (PID %s)", speaker_name, process.pid)
        try:
            while True:
                chunk = process.stdout.read(4096)
                if not chunk:
                    break
                yield chunk
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)
            capture_thread.join(timeout=2)
            error_thread.join(timeout=2)
            LOG.info("Stopped WASAPI loopback capture")

    def stream(self, command: list[str], kind: str):
        self.check_ffmpeg()
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0
        )
        assert process.stdout is not None and process.stderr is not None

        def drain_errors():
            for raw_line in iter(process.stderr.readline, b""):
                line = raw_line.decode("utf-8", errors="replace").strip()
                if line:
                    LOG.warning("FFmpeg %s capture: %s", kind, line)

        error_thread = threading.Thread(
            target=drain_errors, name=f"localcast-{kind}-errors", daemon=True
        )
        error_thread.start()
        started_at = time.monotonic()
        LOG.info("Started %s capture (PID %s)", kind, process.pid)
        requested_stop = False
        stream_completed = False
        frame_count = 0
        first_frame_at = None
        try:
            if kind == "video":
                for frame in self._jpeg_frames(process.stdout):
                    frame_count += 1
                    if first_frame_at is None:
                        first_frame_at = time.monotonic()
                        LOG.info(
                            "First video frame ready (PID %s, %d bytes, %.3fs after start)",
                            process.pid, len(frame), first_frame_at - started_at,
                        )
                    yield frame
            else:
                while True:
                    chunk = process.stdout.read(4096)
                    if not chunk:
                        break
                    yield chunk
            stream_completed = True
        finally:
            # A closed HTTP response closes this generator. That is different
            # from FFmpeg reaching EOF on its own and must be visible in logs.
            client_closed = not stream_completed
            if process.poll() is None:
                requested_stop = True
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)
            error_thread.join(timeout=2)
            exit_code = process.poll()
            elapsed = time.monotonic() - started_at
            if kind == "video":
                LOG.info(
                    "Video stream ended (PID %s, reason=%s, frames=%d, first_frame=%s, "
                    "duration=%.2fs, ffmpeg_exit=%s, terminated_by_server=%s)",
                    process.pid,
                    "client_closed" if client_closed else "ffmpeg_eof",
                    frame_count,
                    "yes" if first_frame_at is not None else "no",
                    elapsed,
                    exit_code,
                    requested_stop,
                )
                if frame_count == 0:
                    LOG.error(
                        "Video capture produced zero JPEG frames (PID %s, duration %.2fs, exit code %s)",
                        process.pid, elapsed, exit_code,
                    )
            if exit_code not in (0, None) and not requested_stop:
                LOG.error("FFmpeg %s capture exited unexpectedly with code %s", kind, exit_code)
            elif kind != "video":
                LOG.info("Stopped %s capture (exit code %s)", kind, exit_code)

    @staticmethod
    def _jpeg_frames(pipe):
        """Extract complete JPEG frames, tolerating arbitrary pipe chunk boundaries."""
        buffer = bytearray()
        start_marker, end_marker = b"\xff\xd8", b"\xff\xd9"
        while True:
            chunk = pipe.read(64 * 1024)
            if not chunk:
                return
            buffer.extend(chunk)
            while True:
                start = buffer.find(start_marker)
                if start < 0:
                    if len(buffer) > 1:
                        del buffer[:-1]
                    break
                if start:
                    del buffer[:start]
                end = buffer.find(end_marker, 2)
                if end < 0:
                    break
                frame_end = end + 2
                frame = bytes(buffer[:frame_end])
                del buffer[:frame_end]
                yield frame


class LocalCastHandler(BaseHTTPRequestHandler):
    server_version = "LocalCast/0.5"

    def log_message(self, fmt: str, *args: Any) -> None:
        LOG.info("%s - %s", self.address_string(), fmt % args)

    @property
    def streams(self) -> StreamProcesses:
        return self.server.streams  # type: ignore[attr-defined]

    def _send_text(self, status: int, body: str, content_type: str = "text/plain; charset=utf-8"):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urlsplit(self.path)
        path = parsed.path

        if path in ("/", "/index.html"):
            try:
                page = WEB_PAGE.read_text(encoding="utf-8")
            except OSError:
                self._send_text(500, "LocalCast web page is missing.")
                return
            self._send_text(200, page, "text/html; charset=utf-8")
            return

        if path == "/health":
            self._send_text(200, "ok\n")
            return

        if path == "/rtsp/status":
            self._send_text(200, json.dumps(self.server.rtsp.status()), "application/json; charset=utf-8")
            return


        if path == "/dlna/device.xml":
            self._send_text(200, self.server.dlna.device_xml(), "text/xml; charset=utf-8")
            return

        if path == "/dlna/content-directory.xml":
            self._send_text(200, self.server.dlna.content_directory_scpd(), "text/xml; charset=utf-8")
            return

        if path == "/dlna/connection-manager.xml":
            self._send_text(200, self.server.dlna.connection_manager_scpd(), "text/xml; charset=utf-8")
            return

        if path == "/dlna/live.ts":
            from urllib.parse import parse_qs
            query = parse_qs(parsed.query)
            profile = query.get("profile", ["1080p60"])[0]
            device = query.get("device", [None])[0]
            if not self.streams.acquire_av_session(timeout=3.0):
                self._send_text(503, "Another desktop/audio stream is already active. Close the other viewer and retry.\n")
                return
            try:
                self.streams.av_command(profile)
                self.streams.check_ffmpeg()
            except (KeyError, ValueError, RuntimeError) as exc:
                self.streams.release_av_session()
                self._send_text(400, str(exc))
                return
            self.send_response(200)
            self.send_header("Content-Type", "video/mpeg")
            self.send_header("Cache-Control", "no-store")
            self.send_header("transferMode.dlna.org", "Streaming")
            self.send_header("contentFeatures.dlna.org", "DLNA.ORG_OP=00;DLNA.ORG_CI=0;DLNA.ORG_FLAGS=01700000000000000000000000000000")
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                for payload in self.streams.av_stream(profile, device):
                    self.wfile.write(payload)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                LOG.info("DLNA TV disconnected")
            except (OSError, RuntimeError) as exc:
                LOG.warning("DLNA stream ended: %s", exc)
            finally:
                self.streams.release_av_session()
                self.close_connection = True
            return

        if path == "/audio-devices":
            try:
                devices = self.streams.audio_devices()
                self._send_text(200, json.dumps(devices), "application/json; charset=utf-8")
            except Exception as exc:
                LOG.exception("Unable to enumerate Windows playback devices")
                self._send_text(503, json.dumps({"error": str(exc)}), "application/json; charset=utf-8")
            return

        if path == "/video.mjpg":
            from urllib.parse import parse_qs
            profile = parse_qs(parsed.query).get("profile", ["480p15"])[0]
            try:
                command = self.streams.video_command(profile)
                self.streams.check_ffmpeg()
            except (KeyError, ValueError, RuntimeError) as exc:
                self._send_text(400, str(exc))
                return
            self._stream_response(
                "multipart/x-mixed-replace; boundary=localcastframe",
                command, "video", multipart=True,
            )
            return

        if path == "/av.mp4":
            from urllib.parse import parse_qs
            query = parse_qs(parsed.query)
            profile = query.get("profile", ["1080p60"])[0]
            device = query.get("device", [None])[0]
            try:
                self.streams.av_mp4_command(profile)
                self.streams.check_ffmpeg()
                subscription = self.streams.subscribe_av_stream(profile, device)
            except (KeyError, ValueError, RuntimeError) as exc:
                from .fanout import StreamBusyError, StreamNotReadyError
                status = 409 if isinstance(exc, StreamBusyError) else 503 if isinstance(exc, StreamNotReadyError) else 400
                self._send_text(status, str(exc) + "\n")
                return
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("Pragma", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            stream_started = time.monotonic()
            bytes_sent = 0
            end_reason = "ffmpeg_eof"
            try:
                for payload in subscription:
                    self.wfile.write(payload)
                    self.wfile.flush()
                    bytes_sent += len(payload)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                end_reason = "client_disconnect"
            except (OSError, RuntimeError) as exc:
                end_reason = "server_or_stream_error"
                LOG.warning("Combined A/V stream ended: %s", exc)
            finally:
                LOG.info(
                    "Combined A/V HTTP session ended (client=%s, reason=%s, bytes=%d, duration=%.2fs)",
                    self.client_address[0], end_reason, bytes_sent, time.monotonic() - stream_started,
                )
                subscription.close()
                self.close_connection = True
            return

        if path == "/video.mp4":
            from urllib.parse import parse_qs
            profile = parse_qs(parsed.query).get("profile", ["1080p60"])[0]
            try:
                command = self.streams.h264_command(profile)
                self.streams.check_ffmpeg()
            except (KeyError, ValueError, RuntimeError) as exc:
                self._send_text(400, str(exc))
                return
            self._stream_response("video/mp4", command, "h264", multipart=False)
            return

        if path == "/audio.mp3":
            try:
                self.streams.check_ffmpeg()
                from urllib.parse import parse_qs
                selected = parse_qs(parsed.query).get("device", [None])[0]
                audio_chunks = self.streams.audio_stream(selected)
                first_chunk = next(audio_chunks, None)
                if first_chunk is None:
                    self._send_text(503, "Audio capture produced no data. Check the LocalCast console for the WASAPI error.")
                    return
            except Exception as exc:
                LOG.exception("Unable to start system-audio stream")
                self._send_text(503, f"Unable to start system-audio capture: {exc}")
                return
            self._stream_audio_response(audio_chunks, first_chunk)
            return

        self._send_text(404, "Not found")


    def do_HEAD(self):
        if urlsplit(self.path).path == "/dlna/live.ts":
            self.send_response(200)
            self.send_header("Content-Type", "video/mpeg")
            self.send_header("Accept-Ranges", "none")
            self.send_header("transferMode.dlna.org", "Streaming")
            self.send_header("Connection", "close")
            self.end_headers()
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        parsed = urlsplit(self.path)
        services = {
            "/dlna/control/content-directory": "content-directory",
            "/dlna/control/connection-manager": "connection-manager",
        }
        if parsed.path in ("/rtsp/start", "/rtsp/stop"):
            if parsed.path == "/rtsp/stop":
                self.server.rtsp.stop()
                self._send_text(200, json.dumps(self.server.rtsp.status()), "application/json; charset=utf-8")
                return
            from urllib.parse import parse_qs
            query = parse_qs(parsed.query)
            profile = query.get("profile", ["1080p60"])[0]
            device = query.get("device", [None])[0]
            try:
                result = self.server.rtsp.start(profile, device)
                self._send_text(200, json.dumps(result), "application/json; charset=utf-8")
            except (KeyError, ValueError, RuntimeError, OSError) as exc:
                LOG.warning("Unable to start RTSP output: %s", exc)
                self._send_text(503, json.dumps({"error": str(exc)}), "application/json; charset=utf-8")
            return

        service = services.get(parsed.path)
        if service is None:
            self._send_text(404, "Not found")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            action, args = self.server.dlna.parse_soap(service, body)
            response = self.server.dlna.soap_response(service, action, args)
        except (ValueError, ET.ParseError, KeyError) as exc:
            LOG.warning("Invalid DLNA SOAP request: %s", exc)
            self._send_text(500, "Invalid UPnP action")
            return
        data = response.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", 'text/xml; charset="utf-8"')
        self.send_header("Content-Length", str(len(data)))
        self.send_header("EXT", "")
        self.end_headers()
        self.wfile.write(data)

    def _stream_audio_response(self, chunks, first_chunk: bytes):
        self.send_response(200)
        self.send_header("Content-Type", "audio/mpeg")
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(first_chunk)
            self.wfile.flush()
            for payload in chunks:
                self.wfile.write(payload)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            LOG.debug("audio client disconnected")
        except OSError as exc:
            LOG.warning("audio stream ended: %s", exc)
        finally:
            close = getattr(chunks, "close", None)
            if close:
                close()
            self.close_connection = True

    def _stream_response(self, content_type: str, command: list[str], kind: str, multipart: bool):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        started_at = time.monotonic()
        payload_count = 0
        byte_count = 0
        end_reason = "stream_eof"
        try:
            for payload in self.streams.stream(command, kind):
                if multipart:
                    packet = (
                        b"--localcastframe\r\n"
                        b"Content-Type: image/jpeg\r\n"
                        + f"Content-Length: {len(payload)}\r\n\r\n".encode("ascii")
                        + payload + b"\r\n"
                    )
                else:
                    packet = payload
                self.wfile.write(packet)
                self.wfile.flush()
                payload_count += 1
                byte_count += len(payload)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            end_reason = "client_disconnect"
        except (OSError, RuntimeError) as exc:
            end_reason = "write_or_stream_error"
            LOG.warning("%s stream ended: %s", kind, exc)
        finally:
            LOG.info(
                "HTTP %s response ended (reason=%s, payloads_sent=%d, bytes_sent=%d, duration=%.2fs)",
                kind, end_reason, payload_count, byte_count, time.monotonic() - started_at,
            )
            self.close_connection = True


class LocalCastServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, config):
        super().__init__(address, handler)
        self.streams = StreamProcesses(config)
        from .rtsp import RtspOutput
        self.rtsp = RtspOutput(config, self.streams)
        from .dlna import DlnaMediaServer
        dlna_host = preferred_local_address() or "127.0.0.1"
        self.dlna = DlnaMediaServer(dlna_host, self.server_port)


def main() -> int:
    parser = argparse.ArgumentParser(description="Stream this Windows desktop to a TV browser.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config = load_config(args.config)
    host, port = str(config["host"]), int(config["port"])
    server = LocalCastServer((host, port), LocalCastHandler, config)
    LOG.info("LocalCast listening on %s:%s", host, port)
    if server.dlna.start():
        LOG.info("DLNA media server advertised as LocalCast Desktop Stream at %s", server.dlna.base_url)
    else:
        LOG.warning("DLNA discovery is unavailable; browser streaming remains available")
    LOG.info("Open http://127.0.0.1:%s/ on this PC", port)
    for address in local_addresses():
        LOG.info("Open http://%s:%s/ on your TV", address, port)
    if shutil.which(str(config.get("ffmpeg", "ffmpeg"))) is None:
        LOG.warning("FFmpeg is not on PATH. Install it before starting a stream.")
    LOG.info("Press Ctrl+C to stop LocalCast.")
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        LOG.info("Stopping LocalCast...")
    finally:
        server.rtsp.stop()
        server.dlna.stop()
        server.streams.stop_all()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
