from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable, Iterator

LOG = logging.getLogger("localcast")

_END = object()


class StreamBusyError(RuntimeError):
    """The active shared capture uses a different profile or audio device."""


class StreamNotReadyError(RuntimeError):
    """The shared capture did not produce an MP4 initialization segment in time."""


class StreamSubscription:
    def __init__(self, hub: "SharedAvStream", token: int, chunks: queue.Queue):
        self._hub = hub
        self._token = token
        self._chunks = chunks
        self._closed = False

    def __iter__(self) -> Iterator[bytes]:
        try:
            while True:
                item = self._chunks.get()
                if item is _END:
                    return
                if isinstance(item, BaseException):
                    raise RuntimeError(f"Shared A/V capture failed: {item}") from item
                yield item
        finally:
            self.close()

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._hub.unsubscribe(self._token)


class SharedAvStream:
    """One fMP4 producer with isolated, bounded per-viewer subscriber queues.

    MP4 boxes are parsed across arbitrary pipe reads. The init segment is cached,
    and media is delivered as complete moof/mdat fragment groups so a late joiner
    never starts in the middle of a fragment.
    """

    def __init__(self, source_factory: Callable[[str, str], Iterator[bytes]], queue_size: int = 16):
        self._source_factory = source_factory
        self._queue_size = queue_size
        self._condition = threading.Condition()
        self._subscribers: dict[int, queue.Queue] = {}
        self._next_token = 1
        self._profile: str | None = None
        self._device: str | None = None
        self._init_segment: bytes | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._failure: BaseException | None = None

    @staticmethod
    def _boxes(chunks: Iterator[bytes]):
        pending = bytearray()
        for chunk in chunks:
            pending.extend(chunk)
            while len(pending) >= 8:
                size = int.from_bytes(pending[:4], "big")
                header_size = 8
                if size == 1:
                    if len(pending) < 16:
                        break
                    size = int.from_bytes(pending[8:16], "big")
                    header_size = 16
                elif size == 0:
                    raise ValueError("Unexpected size-zero ISO-BMFF box in live stream")
                if size < header_size:
                    raise ValueError("Invalid ISO-BMFF box size")
                if len(pending) < size:
                    break
                box = bytes(pending[:size])
                del pending[:size]
                yield box
        if pending:
            LOG.warning("Discarding %d trailing bytes after fragmented-MP4 EOF", len(pending))

    @property
    def is_active(self) -> bool:
        with self._condition:
            return self._thread is not None and self._thread.is_alive()

    def subscribe(self, profile: str, device: str | None, ready_timeout: float = 20.0) -> StreamSubscription:
        requested_device = device or "default"
        deadline = time.monotonic() + ready_timeout
        with self._condition:
            while self._thread is not None and not self._thread.is_alive() and self._subscribers:
                self._condition.wait(timeout=0.1)
            if self._thread is not None and self._stop.is_set() and self._thread.is_alive():
                if not self._condition.wait_for(lambda: self._thread is None, timeout=max(0.0, deadline - time.monotonic())):
                    raise StreamNotReadyError("The previous shared capture is still shutting down; retry shortly.")
            if self._thread is not None and self._thread.is_alive():
                if (profile, requested_device) != (self._profile, self._device):
                    raise StreamBusyError(
                        f"A shared stream is already running with profile {self._profile} "
                        f"and audio device {self._device}. Join that stream or wait for all viewers to disconnect."
                    )
            else:
                self._profile = profile
                self._device = requested_device
                self._init_segment = None
                self._failure = None
                self._stop.clear()
                self._thread = threading.Thread(target=self._produce, name="localcast-av-fanout", daemon=True)
                self._thread.start()

            token = self._next_token
            self._next_token += 1
            chunks: queue.Queue = queue.Queue(maxsize=self._queue_size)
            self._subscribers[token] = chunks
            if self._init_segment is not None:
                chunks.put_nowait(self._init_segment)

        remaining = max(0.0, deadline - time.monotonic())
        with self._condition:
            ready = self._condition.wait_for(
                lambda: self._init_segment is not None or self._failure is not None or self._thread is None,
                timeout=remaining,
            )
            if not ready or self._init_segment is None:
                failure = self._failure
                self._subscribers.pop(token, None)
                if not self._subscribers:
                    self._stop.set()
                    self._condition.notify_all()
                if failure:
                    raise StreamNotReadyError(f"Unable to start shared A/V capture: {failure}") from failure
                raise StreamNotReadyError("FFmpeg did not produce a fragmented-MP4 initialization segment in time.")
        return StreamSubscription(self, token, chunks)

    def unsubscribe(self, token: int) -> None:
        with self._condition:
            self._subscribers.pop(token, None)
            if not self._subscribers:
                self._stop.set()
                self._condition.notify_all()

    def stop(self) -> None:
        with self._condition:
            self._stop.set()
            for chunks in self._subscribers.values():
                self._finish_queue(chunks)
            self._subscribers.clear()
            self._condition.notify_all()
            thread = self._thread
        if thread and thread is not threading.current_thread():
            thread.join(timeout=5)

    @staticmethod
    def _finish_queue(chunks: queue.Queue) -> None:
        # A full queue must not prevent a blocked HTTP iterator from being
        # released. Drop stale payloads for a subscriber being disconnected.
        while True:
            try:
                chunks.get_nowait()
            except queue.Empty:
                break
        try:
            chunks.put_nowait(_END)
        except queue.Full:
            pass

    def _broadcast(self, payload: bytes) -> None:
        failed = []
        with self._condition:
            for token, chunks in self._subscribers.items():
                try:
                    chunks.put_nowait(payload)
                except queue.Full:
                    failed.append(token)
            for token in failed:
                chunks = self._subscribers.pop(token, None)
                if chunks is not None:
                    self._finish_queue(chunks)
                LOG.warning("Disconnecting slow A/V viewer (subscriber=%s, queue_limit=%d)", token, self._queue_size)
            if not self._subscribers:
                self._stop.set()
            self._condition.notify_all()

    def _produce(self) -> None:
        init_parts: list[bytes] = []
        init_complete = False
        fragment_parts: list[bytes] = []
        source = None
        try:
            source = self._source_factory(self._profile, self._device)
            for box in self._boxes(source):
                if self._stop.is_set():
                    break
                box_type = box[4:8]
                if not init_complete:
                    if box_type == b"moof":
                        init_segment = b"".join(init_parts)
                        if not init_segment:
                            raise ValueError("Fragmented MP4 stream omitted its initialization segment")
                        init_complete = True
                        with self._condition:
                            self._init_segment = init_segment
                            for chunks in self._subscribers.values():
                                try:
                                    chunks.put_nowait(init_segment)
                                except queue.Full:
                                    pass
                            self._condition.notify_all()
                        fragment_parts = [box]
                    else:
                        init_parts.append(box)
                    continue

                if box_type == b"moof":
                    if fragment_parts:
                        self._broadcast(b"".join(fragment_parts))
                    fragment_parts = [box]
                elif fragment_parts:
                    fragment_parts.append(box)

            if fragment_parts and not self._stop.is_set():
                self._broadcast(b"".join(fragment_parts))
        except BaseException as exc:
            self._failure = exc
            LOG.exception("Shared A/V producer failed")
            with self._condition:
                for chunks in self._subscribers.values():
                    while True:
                        try:
                            chunks.get_nowait()
                        except queue.Empty:
                            break
                    try:
                        chunks.put_nowait(exc)
                        chunks.put_nowait(_END)
                    except queue.Full:
                        self._finish_queue(chunks)
                self._condition.notify_all()
        finally:
            close = getattr(source, "close", None)
            if close:
                try:
                    close()
                except Exception:
                    LOG.debug("Error closing shared A/V source", exc_info=True)
            with self._condition:
                pending_queues = list(self._subscribers.values())
            # Preserve already-produced media at normal EOF; append the end
            # marker behind queued fragments so clients can drain them.
            for chunks in pending_queues:
                try:
                    chunks.put(_END, timeout=1.0)
                except queue.Full:
                    self._finish_queue(chunks)
            with self._condition:
                self._subscribers.clear()
                self._thread = None
                self._profile = None
                self._device = None
                self._init_segment = None
                self._stop.clear()
                self._condition.notify_all()
