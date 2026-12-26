import tempfile
import unittest
from pathlib import Path

from localcast.rtsp import RtspOutput
from localcast.server import StreamProcesses


class RtspOutputTests(unittest.TestCase):
    def setUp(self):
        self.config = {
            "ffmpeg": "ffmpeg",
            "video": {"width": 854, "height": 480, "fps": 15, "jpeg_quality": 8},
            "video_profiles": {
                "1080p60": {"width": 1920, "height": 1080, "fps": 60, "bitrate": "12000k"},
                "720p60": {"width": 1280, "height": 720, "fps": 60, "bitrate": "6000k"},
            },
            "audio": {"sample_rate": 48000, "bitrate": "192k"},
            "rtsp": {"server": "missing-mediamtx.exe", "port": 8554, "path": "live"},
        }
        self.streams = StreamProcesses(self.config)
        self.output = RtspOutput(self.config, self.streams)

    def test_publisher_remuxes_h264_aac_without_reencoding_over_rtsp_tcp(self):
        command = self.output.publisher_command("ffmpeg", "rtsp://127.0.0.1:8554/live")
        self.assertIn("-c", command)
        self.assertEqual(command[command.index("-c") + 1], "copy")
        self.assertEqual(command[command.index("-f") + 1], "rtsp")
        self.assertEqual(command[command.index("-rtsp_transport") + 1], "tcp")
        self.assertIn("pipe:0", command)
        self.assertIn("rtsp://127.0.0.1:8554/live", command)
        self.assertIn("-muxdelay", command)
        self.assertEqual(command[command.index("-probesize") + 1], "32768")
        self.assertEqual(command[command.index("-analyzeduration") + 1], "100000")

    def test_rtsp_capture_uses_one_second_gop(self):
        self.streams.h264_encoder = lambda: "libx264"
        command = self.streams.av_command("1080p60", gop_seconds=1)
        self.assertEqual(command[command.index("-g") + 1], "60")
        self.assertEqual(command[command.index("-keyint_min") + 1], "60")

    def test_missing_mediamtx_reports_install_command_without_reserving_capture(self):
        with self.assertRaisesRegex(RuntimeError, "install-mediamtx.ps1"):
            self.output.start("1080p60")
        self.assertFalse(self.streams._av_session_lock.locked())

    def test_stop_without_rtsp_does_not_release_another_capture_reservation(self):
        self.assertTrue(self.streams.acquire_av_session())
        self.output.stop()
        self.assertTrue(self.streams._av_session_lock.locked())
        self.streams.release_av_session()

    def test_stop_releases_only_its_own_reserved_capture(self):
        class FakeProcess:
            returncode = None
            def poll(self):
                return self.returncode
            def terminate(self):
                self.returncode = 0
            def wait(self, timeout=None):
                return self.returncode

        self.assertTrue(self.streams.acquire_av_session())
        self.output._reserved = True
        self.output._publisher = FakeProcess()
        self.output._server = FakeProcess()
        self.output.stop()
        self.assertFalse(self.streams._av_session_lock.locked())

    def test_status_exposes_default_lan_rtsp_endpoint(self):
        status = self.output.status()
        self.assertFalse(status["running"])
        self.assertFalse(status["publisher_alive"])
        self.assertEqual(status["port"], 8554)
        self.assertEqual(status["path"], "live")
        self.assertTrue(status["url"].startswith("rtsp://"))
        self.assertEqual(status["local_url"], "rtsp://127.0.0.1:8554/live")

    def test_invalid_profile_is_rejected_before_capture_reservation(self):
        with self.assertRaisesRegex(ValueError, "Unknown video profile"):
            self.streams.av_command("4k")
        self.assertFalse(self.streams._av_session_lock.locked())


if __name__ == "__main__":
    unittest.main()
