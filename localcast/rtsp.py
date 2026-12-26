from __future__ import annotations

import logging
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

LOG = logging.getLogger("localcast.rtsp")


class RtspOutput:
    """Publish the existing H.264/AAC capture through a local MediaMTX RTSP server."""

    def __init__(self, config: dict[str, Any], streams):
        settings = config.get("rtsp", {})
        self.streams = streams
        self.binary = str(settings.get("server", "tools/mediamtx/mediamtx.exe"))
        self.host = str(settings.get("host", "0.0.0.0"))
        self.port = int(settings.get("port", 8554))
        self.path = str(settings.get("path", "live")).strip("/")
        self._lock = threading.RLock()
        self._server: subprocess.Popen | None = None
        self._publisher: subprocess.Popen | None = None
        self._feeder: threading.Thread | None = None
        self._profile: str | None = None
        self._device: str | None = None
        self._error: str | None = None
        self._stopping = threading.Event()

    def _binary_path(self) -> str | None:
        candidate = Path(self.binary)
        if not candidate.is_absolute():
            candidate = Path.cwd() / candidate
        if candidate.is_file():
            return str(candidate)
        return shutil.which(self.binary)

    def _url(self, address: str = "127.0.0.1") -> str:
        return f"rtsp://{address}:{self.port}/{self.path}"

    def status(self) -> dict[str, Any]:
        with self._lock:
            running = self._publisher is not None and self._publisher.poll() is None
            return {
                "running": running,
                "url": self._url(),
                "port": self.port,
                "path": self.path,
                "profile": self._profile,
                "error": self._error,
            }

    def start(self, profile: str = "1080p60", device: str | None = None) -> dict[str, Any]:
        with self._lock:
            if self._publisher is not None and self._publisher.poll() is None:
                if self._profile == profile and self._device == device:
                    return self.status()
                raise RuntimeError("RTSP is already running with a different profile or audio device. Stop it before changing settings.")
            binary = self._binary_path()
            if not binary:
                raise RuntimeError(
                    "MediaMTX was not found. Run install-mediamtx.ps1 from the LocalCast folder, "
                    "or set rtsp.server in localcast/config.json."
                )
            self.streams.av_command(profile)  # Validate the requested profile before reserving capture.
            if not self.streams.acquire_av_session():
                raise RuntimeError("Another browser or DLNA A/V stream is active. Disconnect it before starting RTSP.")
            try:
                self._stopping.clear()
                self._error = None
                self._server = subprocess.Popen(
                    [binary], cwd=str(Path(binary).resolve().parent),
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                self._wait_for_server()
                url = self._url()
                ffmpeg = self.streams.ffmpeg
                command = [
                    ffmpeg, "-hide_banner", "-loglevel", "warning",
                    "-fflags", "nobuffer", "-flags", "low_delay",
                    "-i", "pipe:0", "-map", "0:v:0", "-map", "0:a:0",
                    "-c", "copy", "-f", "rtsp", "-rtsp_transport", "tcp", url,
                ]
                self.streams.check_ffmpeg()
                self._publisher = subprocess.Popen(
                    command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE, bufsize=0,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                self._profile, self._device = profile, device
                self._feeder = threading.Thread(
                    target=self._feed_capture, args=(profile, device),
                    name="localcast-rtsp-publisher", daemon=True,
                )
                self._feeder.start()
                LOG.info("RTSP publishing started at %s (profile=%s)", url, profile)
                return self.status()
            except Exception:
                self._stop_processes()
                self.streams.release_av_session()
                raise

    def _wait_for_server(self) -> None:
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if self._server is None or self._server.poll() is not None:
                raise RuntimeError("MediaMTX exited while starting. Check its executable and configuration.")
            probe = socket.socket()
            try:
                probe.settimeout(0.2)
                probe.connect(("127.0.0.1", self.port))
                return
            except OSError:
                time.sleep(0.1)
            finally:
                probe.close()
        raise RuntimeError(f"MediaMTX did not open RTSP port {self.port}.")

    def _feed_capture(self, profile: str, device: str | None) -> None:
        publisher = self._publisher
        if publisher is None or publisher.stdin is None:
            return
        try:
            for payload in self.streams.av_stream(profile, device, container="mpegts"):
                if self._stopping.is_set() or publisher.poll() is not None:
                    break
                publisher.stdin.write(payload)
                publisher.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            if not self._stopping.is_set():
                self._error = f"RTSP publisher input closed: {exc}"
                LOG.warning(self._error)
        except Exception as exc:
            self._error = str(exc)
            LOG.exception("RTSP capture failed")
        finally:
            try:
                publisher.stdin.close()
            except OSError:
                pass

    def _stop_processes(self) -> None:
        self._stopping.set()
        publisher, self._server = self._publisher, self._server
        self._publisher = None
        self._server = None
        if publisher is not None:
            try:
                if publisher.poll() is None:
                    publisher.terminate()
                    try:
                        publisher.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        publisher.kill()
                        publisher.wait(timeout=2)
            except OSError:
                LOG.exception("Unable to stop RTSP FFmpeg publisher")
        feeder = self._feeder
        self._feeder = None
        if feeder is not None and feeder is not threading.current_thread():
            feeder.join(timeout=4)
        if self.streams:
            self.streams.release_av_session()
        if publisher is not None and publisher.stderr is not None:
            try:
                detail = publisher.stderr.read().decode("utf-8", errors="replace").strip()
                if detail:
                    LOG.info("RTSP publisher: %s", detail[-2000:])
            except OSError:
                pass
        if self._server is not None:
            self._server = None
        if self._server_process_alive(self._server):
            pass
        if self._server_process_alive(locals().get("server")):
            self._terminate(locals()["server"])

    @staticmethod
    def _server_process_alive(process) -> bool:
        return process is not None and process.poll() is None

    @staticmethod
    def _terminate(process) -> None:
        try:
            process.terminate()
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)
        except OSError:
            LOG.exception("Unable to stop MediaMTX")

    def stop(self) -> None:
        with self._lock:
            server = self._server
            self._stopping.set()
            publisher = self._publisher
            self._publisher = None
            self._server = None
            if publisher is not None:
                try:
                    if publisher.poll() is None:
                        publisher.terminate()
                        try:
                            publisher.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            publisher.kill()
                            publisher.wait(timeout=2)
                except OSError:
                    LOG.exception("Unable to stop RTSP FFmpeg publisher")
            feeder = self._feeder
            self._feeder = None
            if feeder is not None and feeder is not threading.current_thread():
                feeder.join(timeout=4)
            if server is not None:
                self._terminate(server)
            self.streams.release_av_session()
            self._profile = None
            self._device = None
            LOG.info("RTSP output stopped")
