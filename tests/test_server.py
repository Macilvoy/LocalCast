import io
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path

from localcast.server import LocalCastHandler, LocalCastServer, StreamProcesses


class StreamCommandTests(unittest.TestCase):
    def setUp(self):
        self.config = {
            "ffmpeg": "ffmpeg",
            "video": {"width": 1280, "height": 720, "fps": 60, "jpeg_quality": 5},
            "video_profiles": {
                "480p15": {"width": 854, "height": 480, "fps": 15, "jpeg_quality": 8},
                "480p24": {"width": 854, "height": 480, "fps": 24, "jpeg_quality": 8},
                "720p60": {"width": 1280, "height": 720, "fps": 60, "bitrate": "6000k"},
                "1080p60": {"width": 1920, "height": 1080, "fps": 60, "bitrate": "12000k"},
                "720p30": {"width": 1280, "height": 720, "fps": 30, "jpeg_quality": 5},
                "1080p30": {"width": 1920, "height": 1080, "fps": 30, "jpeg_quality": 6},
                "720p15": {"width": 1280, "height": 720, "fps": 15, "jpeg_quality": 5},
                
            },
            "audio": {"bitrate": "192k", "sample_rate": 48000},
        }
        self.streams = StreamProcesses(self.config)

    def test_only_one_combined_av_session_can_be_active(self):
        self.assertTrue(self.streams.acquire_av_session())
        self.assertFalse(self.streams.acquire_av_session())
        self.streams.release_av_session()
        self.assertTrue(self.streams.acquire_av_session())
        self.streams.release_av_session()

    def test_combined_av_session_waits_for_previous_viewer_to_disconnect(self):
        import threading
        import time

        self.assertTrue(self.streams.acquire_av_session())
        acquired = threading.Event()
        result = []

        def acquire_after_release():
            result.append(self.streams.acquire_av_session(timeout=1.0))
            acquired.set()

        waiter = threading.Thread(target=acquire_after_release)
        waiter.start()
        time.sleep(0.05)
        self.streams.release_av_session()
        self.assertTrue(acquired.wait(timeout=1.5))
        waiter.join(timeout=1.0)
        self.assertEqual(result, [True])
        self.streams.release_av_session()

    def test_browser_and_dlna_captures_are_mutually_exclusive(self):
        from localcast.fanout import StreamBusyError

        self.assertTrue(self.streams.acquire_av_session())
        with self.assertRaises(StreamBusyError):
            self.streams.subscribe_av_stream("1080p60")
        self.streams.release_av_session()

    def test_stop_all_terminates_registered_ffmpeg_processes(self):
        class FakeProcess:
            pid = 12345
            returncode = None

            def poll(self):
                return self.returncode

            def terminate(self):
                self.returncode = 0

            def wait(self, timeout=None):
                return self.returncode

        process = FakeProcess()
        self.streams._active_processes[process.pid] = process
        self.streams.stop_all()
        self.assertEqual(process.returncode, 0)
        self.assertNotIn(process.pid, self.streams._active_processes)

    def test_1080p_command(self):
        command = self.streams.video_command("1080p60")
        self.assertIn("scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2", command)
        self.assertIn("60", command)
        self.assertIn("gdigrab", command)
        self.assertIn("mjpeg", command)
        self.assertNotIn("-video_size", command)

    def test_720p_command(self):
        command = self.streams.video_command("720p60")
        self.assertIn("scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2", command)
        self.assertIn("60", command)
        self.assertNotIn("-video_size", command)

    def test_unknown_profile_is_rejected(self):
        with self.assertRaises(ValueError):
            self.streams.video_command("4k")

    def test_h264_command_is_fragmented_baseline_mp4_at_1080p60(self):
        self.streams.h264_encoder = lambda: "h264_nvenc"
        command = self.streams.h264_command("1080p60")
        self.assertIn("h264_nvenc", command)
        self.assertIn("baseline", command)
        self.assertIn("4.2", command)
        self.assertIn("yuv420p", command)
        self.assertIn("12000k", command)
        self.assertIn("mp4", command)
        self.assertIn("pipe:1", command)
        self.assertTrue(any("empty_moov" in item for item in command))

    def test_h264_command_uses_software_fallback_when_nvenc_unavailable(self):
        self.streams.h264_encoder = lambda: "libx264"
        command = self.streams.h264_command("1080p60")
        self.assertIn("libx264", command)
        self.assertIn("zerolatency", command)

    def test_h264_command_omits_unsupported_scene_threshold(self):
        self.streams.h264_encoder = lambda: "h264_nvenc"
        command = self.streams.h264_command("1080p60")
        self.assertNotIn("-sc_threshold", command)
        self.assertIn("-g", command)
        self.assertIn("12000k", command)

    def test_combined_av_command_is_fragmented_mp4_with_h264_and_aac(self):
        self.streams.h264_encoder = lambda: "h264_nvenc"
        command = self.streams.av_mp4_command("1080p60")
        self.assertIn("h264_nvenc", command)
        self.assertIn("aac", command)
        self.assertIn("12000k", command)
        self.assertIn("f32le", command)
        self.assertIn("pipe:0", command)
        self.assertIn("mp4", command)
        self.assertIn("pipe:1", command)
        self.assertTrue(any("empty_moov" in item for item in command))
        self.assertNotIn("mpegts", command)
        self.assertEqual(command[command.index("-max_interleave_delta") + 1], "100000")

    def test_combined_av_mp4_uses_shallow_video_and_buffered_audio_queues(self):
        self.streams.h264_encoder = lambda: "h264_nvenc"
        command = self.streams.av_mp4_command("1080p60")
        queue_sizes = [
            command[index + 1]
            for index, value in enumerate(command[:-1])
            if value == "-thread_queue_size"
        ]
        self.assertEqual(queue_sizes, ["512", "512"])

    def test_audio_encodes_native_loopback_pcm_as_streaming_mp3(self):
        command = self.streams.audio_command()
        self.assertIn("f32le", command)
        self.assertIn("pipe:0", command)
        self.assertIn("mp3", command)
        self.assertIn("192k", command)
        self.assertIn("libmp3lame", command)
        self.assertIn("-flush_packets", command)
        self.assertIn("-write_xing", command)
        self.assertNotIn("wasapi", command)

    def test_jpeg_parser_handles_noise_and_multiple_frames(self):
        first = b"\xff\xd8first-frame\xff\xd9"
        second = b"\xff\xd8second-frame\xff\xd9"
        frames = list(StreamProcesses._jpeg_frames(io.BytesIO(b"noise" + first + b"gap" + second)))
        self.assertEqual(frames, [first, second])

    def test_jpeg_parser_handles_marker_split_across_reads(self):
        class ChunkReader:
            def __init__(self, chunks):
                self.chunks = iter(chunks)

            def read(self, _size):
                return next(self.chunks, b"")

        frame = b"\xff\xd8content\xff\xd9"
        chunks = [b"junk\xff", b"\xd8content\xff", b"\xd9"]
        self.assertEqual(list(StreamProcesses._jpeg_frames(ChunkReader(chunks))), [frame])


class LocalCastHttpTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.page = Path(self.temp_dir.name) / "index.html"
        self.page.write_text("<html>LocalCast test page</html>", encoding="utf-8")

        import localcast.server as server_module
        self.original_page = server_module.WEB_PAGE
        server_module.WEB_PAGE = self.page

        config = {
            "ffmpeg": "ffmpeg",
            "video": {"width": 1280, "height": 720, "fps": 30, "jpeg_quality": 5},
            "video_profiles": {
                "480p15": {"width": 854, "height": 480, "fps": 15, "jpeg_quality": 8},
                "720p60": {"width": 1280, "height": 720, "fps": 60, "bitrate": "6000k"},
                "1080p60": {"width": 1920, "height": 1080, "fps": 60, "bitrate": "12000k"},
                "720p30": {"width": 1280, "height": 720, "fps": 30, "jpeg_quality": 5},
                "1080p30": {"width": 1920, "height": 1080, "fps": 30, "jpeg_quality": 6},
                "720p15": {"width": 1280, "height": 720, "fps": 15, "jpeg_quality": 5},
            },
            "audio": {"bitrate": "192k", "sample_rate": 48000},
        }
        self.server = LocalCastServer(("127.0.0.1", 0), LocalCastHandler, config)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=2)

    def tearDown(self):
        self.connection.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        import localcast.server as server_module
        server_module.WEB_PAGE = self.original_page
        self.temp_dir.cleanup()

    def test_home_page(self):
        self.connection.request("GET", "/")
        response = self.connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertIn("text/html", response.getheader("Content-Type"))
        self.assertIn(b"LocalCast test page", response.read())

    def test_health(self):
        self.connection.request("GET", "/health")
        response = self.connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(response.read(), b"ok\n")

    def test_rtsp_status_endpoint(self):
        self.connection.request("GET", "/rtsp/status")
        response = self.connection.getresponse()
        self.assertEqual(response.status, 200)
        import json
        payload = json.loads(response.read())
        self.assertFalse(payload["running"])
        self.assertEqual(payload["port"], 8554)
        self.assertEqual(payload["path"], "live")

    def test_unknown_path(self):
        self.connection.request("GET", "/missing")
        response = self.connection.getresponse()
        self.assertEqual(response.status, 404)

    def test_default_video_profile_is_480p15(self):
        profile = self.server.streams.video_command()
        self.assertIn("scale=854:480:force_original_aspect_ratio=decrease,pad=854:480:(ow-iw)/2:(oh-ih)/2", profile)
        self.assertIn("15", profile)
        self.assertNotIn("-video_size", profile)

    def test_audio_devices_endpoint_returns_selectable_outputs(self):
        self.server.streams.audio_devices = lambda: {
            "default": "Speakers",
            "devices": [
                {"name": "Speakers", "is_default": True},
                {"name": "HDMI TV", "is_default": False},
            ],
        }
        self.connection.request("GET", "/audio-devices")
        response = self.connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertIn("application/json", response.getheader("Content-Type"))
        import json
        payload = json.loads(response.read())
        self.assertEqual(payload["default"], "Speakers")
        self.assertEqual([item["name"] for item in payload["devices"]], ["Speakers", "HDMI TV"])

    def test_invalid_video_profile_returns_bad_request(self):
        self.connection.request("GET", "/video.mjpg?profile=4k")
        response = self.connection.getresponse()
        self.assertEqual(response.status, 400)
        self.assertIn(b"Unknown video profile", response.read())

    def test_invalid_combined_av_profile_returns_bad_request(self):
        self.connection.request("GET", "/av.mp4?profile=4k")
        response = self.connection.getresponse()
        self.assertEqual(response.status, 400)
        self.assertIn(b"Unknown video profile", response.read())

    def test_invalid_h264_profile_returns_bad_request(self):
        self.connection.request("GET", "/video.mp4?profile=4k")
        response = self.connection.getresponse()
        self.assertEqual(response.status, 400)
        self.assertIn(b"Unknown video profile", response.read())


if __name__ == "__main__":
    unittest.main()
