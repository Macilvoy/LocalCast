from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from fractions import Fraction
from typing import Any

LOG = logging.getLogger("localcast.webrtc")


class WebRtcTestService:
    """WebRTC codec/decoder diagnostic using a generated moving video pattern."""

    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, name="localcast-webrtc", daemon=True)
        self._ready = threading.Event()
        self._peers: dict[str, Any] = {}
        self._tracks: dict[str, Any] = {}
        self._thread.start()
        if not self._ready.wait(timeout=5):
            raise RuntimeError("WebRTC event loop did not start")

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._ready.set()
        self._loop.run_forever()

    def _submit(self, coroutine, timeout: float = 20):
        return asyncio.run_coroutine_threadsafe(coroutine, self._loop).result(timeout=timeout)

    def create_answer(self, offer_sdp: str, offer_type: str = "offer", timeout: float = 20) -> dict[str, str]:
        return self._submit(self._create_answer(offer_sdp, offer_type), timeout)

    async def _create_answer(self, offer_sdp: str, offer_type: str) -> dict[str, str]:
        try:
            from aiortc import RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
            from aiortc import RTCRtpSender
            from av import VideoFrame
        except ImportError as exc:
            raise RuntimeError("WebRTC test dependencies are missing. Re-run install.bat.") from exc

        class PatternTrack(VideoStreamTrack):
            def __init__(self):
                super().__init__()
                self.frames_generated = 0

            async def recv(self):
                pts, time_base = await self.next_timestamp()
                width, height = 640, 360
                frame = VideoFrame(width=width, height=height, format="yuv420p")
                # Moving luma bars create an obvious visual change and avoid a
                # static frame being mistaken for a successfully running stream.
                y = bytearray(width * height)
                phase = self.frames_generated % width
                for row in range(height):
                    offset = row * width
                    for col in range(width):
                        y[offset + col] = 220 if ((col + phase) // 80) % 2 else 32
                frame.planes[0].update(bytes(y))
                frame.planes[1].update(bytes([90]) * frame.planes[1].buffer_size)
                frame.planes[2].update(bytes([200]) * frame.planes[2].buffer_size)
                frame.pts = pts
                frame.time_base = time_base
                self.frames_generated += 1
                if self.frames_generated == 1:
                    LOG.info("WebRTC diagnostic source generated its first %dx%d frame", width, height)
                if self.frames_generated % 300 == 0:
                    LOG.info("WebRTC diagnostic source generated %d frames", self.frames_generated)
                return frame

        peer_id = uuid.uuid4().hex
        pc = RTCPeerConnection()
        track = PatternTrack()
        self._peers[peer_id] = pc
        self._tracks[peer_id] = track
        pc.addTrack(track)

        @pc.on("connectionstatechange")
        async def on_connectionstatechange():
            LOG.info("WebRTC diagnostic peer %s state: %s", peer_id[:8], pc.connectionState)
            if pc.connectionState in ("failed", "closed", "disconnected"):
                await pc.close()
                self._peers.pop(peer_id, None)
                self._tracks.pop(peer_id, None)

        await pc.setRemoteDescription(RTCSessionDescription(sdp=offer_sdp, type=offer_type))
        answer = await pc.createAnswer()
        await pc.setLocalDescription(answer)
        return {"type": pc.localDescription.type, "sdp": pc.localDescription.sdp, "peer_id": peer_id}

    def get_stats(self, peer_id: str, timeout: float = 5) -> dict[str, Any]:
        return self._submit(self._get_stats(peer_id), timeout)

    async def _get_stats(self, peer_id: str) -> dict[str, Any]:
        pc = self._peers.get(peer_id)
        track = self._tracks.get(peer_id)
        if pc is None or track is None:
            raise KeyError("WebRTC diagnostic session has expired")
        report = await pc.getStats()
        outbound = []
        for stat in report.values():
            if getattr(stat, "type", "") == "outbound-rtp":
                outbound.append({
                    key: getattr(stat, key, None)
                    for key in ("kind", "framesEncoded", "framesSent", "keyFramesEncoded",
                                "packetsSent", "bytesSent", "encoderImplementation")
                    if getattr(stat, key, None) is not None
                })
        return {"source_frames_generated": track.frames_generated, "outbound": outbound,
                "connection_state": pc.connectionState}

    def close(self) -> None:
        async def close_peers():
            peers = list(self._peers.values())
            self._peers.clear()
            self._tracks.clear()
            await asyncio.gather(*(pc.close() for pc in peers), return_exceptions=True)

        if self._loop.is_running():
            future = asyncio.run_coroutine_threadsafe(close_peers(), self._loop)
            try:
                future.result(timeout=5)
            except Exception:
                LOG.exception("Error closing WebRTC peers")
            self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=5)
