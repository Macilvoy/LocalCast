from __future__ import annotations

import asyncio
import logging
import threading
from fractions import Fraction
from typing import Any

LOG = logging.getLogger("localcast.webrtc")


class WebRtcTestService:
    """Small aiortc endpoint that returns a synthetic low-latency test pattern."""

    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, name="localcast-webrtc", daemon=True)
        self._ready = threading.Event()
        self._peers: set[Any] = set()
        self._thread.start()
        if not self._ready.wait(timeout=5):
            raise RuntimeError("WebRTC event loop did not start")

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._ready.set()
        self._loop.run_forever()

    def create_answer(self, offer_sdp: str, offer_type: str = "offer", timeout: float = 20) -> dict[str, str]:
        future = asyncio.run_coroutine_threadsafe(self._create_answer(offer_sdp, offer_type), self._loop)
        return future.result(timeout=timeout)

    async def _create_answer(self, offer_sdp: str, offer_type: str) -> dict[str, str]:
        try:
            from aiortc import RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
            from av import VideoFrame
        except ImportError as exc:
            raise RuntimeError("WebRTC test dependencies are missing. Re-run install.bat.") from exc

        class PatternTrack(VideoStreamTrack):
            def __init__(self):
                super().__init__()
                self._index = 0

            async def recv(self):
                pts, time_base = await self.next_timestamp()
                frame = VideoFrame(width=640, height=360, format="yuv420p")
                frame.planes[0].update(bytes([32 + (self._index % 180)]) * frame.planes[0].buffer_size)
                frame.planes[1].update(bytes([90]) * frame.planes[1].buffer_size)
                frame.planes[2].update(bytes([200]) * frame.planes[2].buffer_size)
                frame.pts = pts
                frame.time_base = time_base
                self._index += 1
                return frame

        pc = RTCPeerConnection()
        self._peers.add(pc)
        pc.addTrack(PatternTrack())

        @pc.on("connectionstatechange")
        async def on_connectionstatechange():
            LOG.info("WebRTC test peer state: %s", pc.connectionState)
            if pc.connectionState in ("failed", "closed", "disconnected"):
                await pc.close()
                self._peers.discard(pc)

        await pc.setRemoteDescription(RTCSessionDescription(sdp=offer_sdp, type=offer_type))
        answer = await pc.createAnswer()
        await pc.setLocalDescription(answer)
        return {"type": pc.localDescription.type, "sdp": pc.localDescription.sdp}

    def close(self) -> None:
        async def close_peers():
            peers = list(self._peers)
            self._peers.clear()
            await asyncio.gather(*(pc.close() for pc in peers), return_exceptions=True)

        if self._loop.is_running():
            future = asyncio.run_coroutine_threadsafe(close_peers(), self._loop)
            try:
                future.result(timeout=5)
            except Exception:
                LOG.exception("Error closing WebRTC peers")
            self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=5)
