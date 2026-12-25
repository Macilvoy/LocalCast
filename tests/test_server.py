import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path

from localcast.server import LocalCastHandler, LocalCastServer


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
            "video": {"width": 1280, "height": 720, "fps": 10, "jpeg_quality": 7},
            "audio": {"bitrate": "128k", "sample_rate": 44100},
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

    def test_unknown_path(self):
        self.connection.request("GET", "/missing")
        response = self.connection.getresponse()
        self.assertEqual(response.status, 404)


if __name__ == "__main__":
    unittest.main()
