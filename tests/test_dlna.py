from __future__ import annotations

import unittest
import xml.etree.ElementTree as ET

from localcast.dlna import (
    CONTENT_TYPE,
    CONNECTION_TYPE,
    DEVICE_TYPE,
    DlnaMediaServer,
)
from localcast.server import StreamProcesses


class DlnaMediaServerTests(unittest.TestCase):
    def setUp(self):
        self.dlna = DlnaMediaServer("192.168.0.10", 8765)

    def test_device_description_advertises_media_server_services(self):
        root = ET.fromstring(self.dlna.device_xml())
        xml = ET.tostring(root, encoding="unicode")
        self.assertIn(DEVICE_TYPE, xml)
        self.assertIn(CONTENT_TYPE, xml)
        self.assertIn(CONNECTION_TYPE, xml)
        self.assertIn("LocalCast Desktop Stream", xml)

    def test_root_browse_returns_one_live_video_item(self):
        result = self.dlna.browse_response("0", "BrowseDirectChildren")
        didl = ET.fromstring(result["Result"])
        items = [node for node in didl if node.tag.endswith("}item")]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].attrib["id"], "live")
        resource = next(node for node in items[0] if node.tag.endswith("}res"))
        self.assertEqual(resource.text, "http://192.168.0.10:8765/dlna/live.ts")
        self.assertEqual(result["NumberReturned"], "1")
        self.assertEqual(result["TotalMatches"], "1")

    def test_browse_metadata_returns_root_container(self):
        result = self.dlna.browse_response("0", "BrowseMetadata")
        root = ET.fromstring(result["Result"])
        self.assertEqual(len(list(root)), 1)
        self.assertTrue(list(root)[0].tag.endswith("}container"))

    def test_invalid_object_is_rejected(self):
        with self.assertRaises(ValueError):
            self.dlna.browse_response("missing", "BrowseDirectChildren")

    def test_content_directory_soap_browse_response(self):
        request = b"""<?xml version="1.0"?>
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
<s:Body><u:Browse xmlns:u="urn:schemas-upnp-org:service:ContentDirectory:1">
<ObjectID>0</ObjectID><BrowseFlag>BrowseDirectChildren</BrowseFlag>
<Filter>*</Filter><StartingIndex>0</StartingIndex><RequestedCount>0</RequestedCount>
<SortCriteria></SortCriteria></u:Browse></s:Body></s:Envelope>"""
        action, args = self.dlna.parse_soap("content-directory", request)
        self.assertEqual(action, "Browse")
        response = self.dlna.soap_response("content-directory", action, args)
        parsed = ET.fromstring(response)
        self.assertTrue(any(node.tag.endswith("}BrowseResponse") for node in parsed.iter()))

    def test_connection_manager_reports_mpeg_transport(self):
        response = self.dlna.soap_response("connection-manager", "GetProtocolInfo", {})
        self.assertIn("http-get:*:video/mpeg:", response)

    def test_av_command_muxes_h264_and_aac_into_mpegts(self):
        streams = StreamProcesses({
            "ffmpeg": "ffmpeg",
            "video": {"width": 854, "height": 480, "fps": 15, "jpeg_quality": 8},
            "video_profiles": {"480p15": {"width": 854, "height": 480, "fps": 15}},
            "audio": {"sample_rate": 48000, "bitrate": "192k"},
        })
        streams.h264_encoder = lambda: "libx264"
        command = streams.av_command("480p15")
        self.assertIn("gdigrab", command)
        self.assertIn("f32le", command)
        self.assertIn("baseline", command)
        self.assertIn("aac", command)
        self.assertIn("mpegts", command)
        self.assertIn("pipe:0", command)
        self.assertIn("pipe:1", command)

    def test_unknown_stream_profile_is_rejected(self):
        streams = StreamProcesses({
            "ffmpeg": "ffmpeg",
            "video": {"width": 854, "height": 480, "fps": 15, "jpeg_quality": 8},
            "video_profiles": {"480p15": {"width": 854, "height": 480, "fps": 15}},
            "audio": {"sample_rate": 48000, "bitrate": "192k"},
        })
        with self.assertRaises(ValueError):
            streams.av_command("2160p")


if __name__ == "__main__":
    unittest.main()
