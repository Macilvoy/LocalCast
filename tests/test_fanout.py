import threading
import time
import unittest

from localcast.fanout import SharedAvStream, StreamBusyError


def box(kind: bytes, payload: bytes = b"x") -> bytes:
    size = 8 + len(payload)
    return size.to_bytes(4, "big") + kind + payload


class SharedAvStreamTests(unittest.TestCase):
    def test_two_viewers_share_one_capture_and_receive_valid_init_and_fragments(self):
        source_started = threading.Event()
        release_source = threading.Event()
        source_calls = []

        def source(profile, device):
            source_calls.append((profile, device))
            yield box(b"ftyp", b"iso6")
            yield box(b"moov", b"init")
            yield box(b"moof", b"fragment-1")
            yield box(b"mdat", b"media-1")
            source_started.set()
            release_source.wait(2)
            yield box(b"moof", b"fragment-2")
            yield box(b"mdat", b"media-2")

        hub = SharedAvStream(source)
        first = hub.subscribe("1080p60", "default")
        self.assertTrue(source_started.wait(1))
        second = hub.subscribe("1080p60", None)

        release_source.set()
        first_items = list(first)
        second_items = list(second)
        self.assertEqual(source_calls, [("1080p60", "default")])
        self.assertEqual(first_items[0], box(b"ftyp", b"iso6") + box(b"moov", b"init"))
        self.assertEqual(second_items[0], first_items[0])
        self.assertEqual(first_items[1], box(b"moof", b"fragment-1") + box(b"mdat", b"media-1"))
        self.assertEqual(second_items[1], first_items[1])

    def test_late_joiner_gets_cached_init_before_next_complete_fragment(self):
        source_ready = threading.Event()
        release_source = threading.Event()

        def source(profile, device):
            yield box(b"ftyp", b"iso6")
            yield box(b"moov", b"init")
            yield box(b"moof", b"first")
            yield box(b"mdat", b"first-media")
            source_ready.set()
            release_source.wait(2)
            yield box(b"moof", b"second")
            yield box(b"mdat", b"second-media")

        hub = SharedAvStream(source)
        first = hub.subscribe("1080p60", None)
        self.assertTrue(source_ready.wait(1))
        second = hub.subscribe("1080p60", None)
        release_source.set()

        first_items = list(first)
        second_items = list(second)
        init_segment = box(b"ftyp", b"iso6") + box(b"moov", b"init")
        self.assertEqual(second_items[0], init_segment)
        self.assertEqual(second_items[1], box(b"moof", b"first") + box(b"mdat", b"first-media"))
        self.assertEqual(first_items[0], init_segment)

    def test_slow_viewer_is_dropped_without_blocking_fast_viewer(self):
        source_ready = threading.Event()
        release_source = threading.Event()

        def source(profile, device):
            yield box(b"ftyp")
            yield box(b"moov")
            yield box(b"moof", b"initial")
            yield box(b"mdat", b"initial-media")
            source_ready.set()
            release_source.wait(2)
            for index in range(8):
                time.sleep(0.01)
                yield box(b"moof", str(index).encode())
                yield box(b"mdat", b"media")

        hub = SharedAvStream(source, queue_size=2)
        slow = hub.subscribe("1080p60", None)
        self.assertTrue(source_ready.wait(1))
        fast = hub.subscribe("1080p60", None)
        received = []

        def drain_fast():
            received.extend(list(fast))

        reader = threading.Thread(target=drain_fast, daemon=True)
        reader.start()
        release_source.set()
        reader.join(timeout=3)
        self.assertFalse(reader.is_alive())
        self.assertGreaterEqual(len(received), 3)
        # Overflow closes only the slow subscriber's iterator.
        self.assertEqual(list(slow), [])

    def test_last_viewer_disconnect_stops_shared_source(self):
        source_ready = threading.Event()
        source_closed = threading.Event()

        def source(profile, device):
            try:
                yield box(b"ftyp")
                yield box(b"moov")
                yield box(b"moof")
                yield box(b"mdat")
                source_ready.set()
                while True:
                    yield box(b"moof")
                    yield box(b"mdat")
            finally:
                source_closed.set()

        hub = SharedAvStream(source)
        viewer = hub.subscribe("1080p60", None)
        self.assertTrue(source_ready.wait(1))
        viewer.close()
        self.assertTrue(source_closed.wait(2))

    def test_incompatible_profile_is_rejected_instead_of_starting_second_encoder(self):
        source_ready = threading.Event()
        release_source = threading.Event()

        def source(profile, device):
            yield box(b"ftyp")
            yield box(b"moov")
            yield box(b"moof")
            yield box(b"mdat")
            source_ready.set()
            release_source.wait(2)

        hub = SharedAvStream(source)
        first = hub.subscribe("1080p60", None)
        self.assertTrue(source_ready.wait(1))
        with self.assertRaises(StreamBusyError):
            hub.subscribe("720p60", None)
        release_source.set()
        list(first)


if __name__ == "__main__":
    unittest.main()
