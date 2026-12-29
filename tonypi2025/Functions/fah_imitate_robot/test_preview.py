"""机身画面和本地只读页的离线测试。"""
from http.client import HTTPConnection
import io
import json
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import preview
import viewer


class PacketTests(unittest.TestCase):
    def test_frame_matches_pose_even_if_capture_is_ahead(self):
        source = Mock()
        camera = preview.PairedCamera(source)
        source.latest_frame.side_effect = [(1, b"first"), (2, b"next"), (3, b"current")]
        camera.latest_frame()
        camera.latest_frame()
        pose = {"time": 1, "points": [[.65, .2]]}
        self.assertEqual(camera.pair(pose), (1, b"first", pose))
        self.assertEqual(camera.pair({"time": .5, "points": [[.5, .6]]}), (3, b"current", {}))

    def test_packet_contains_game_but_not_control_or_credentials(self):
        session = SimpleNamespace(id="session-secret", state={"phase": "reward", "scores": [80]})
        app = SimpleNamespace(games=SimpleNamespace(session=session, vision=SimpleNamespace(error="")),
                              display_voice={"stage": "playing", "reply": "做得好"},
                              robot=SimpleNamespace(error=""), camera=SimpleNamespace(error=""),
                              expires_at=0, owner="session-secret", tab="tab-secret", ticket="key-secret")
        data = preview.pack(app, {"time": 1.2}, b"\xff\xd8test\xff\xd9")
        self.assertNotIn(b"secret", data)
        reader = io.BytesIO(data * 2)
        for _ in range(2):
            frame = preview.read_packet(reader)
            n, size = preview.HEADER.unpack_from(frame)
            info = json.loads(frame[8:8+n])
            self.assertEqual(info["voice"]["reply"], "做得好")
            self.assertEqual(info["game"]["scores"], [80])
            self.assertEqual(frame[-size:], b"\xff\xd8test\xff\xd9")
            self.assertEqual(info["cloud"], 0)

    def test_reject_broken_packets(self):
        for data in (b"", b"F", preview.HEADER.pack(2, 1) + b"{}"):
            with self.assertRaises(EOFError):
                preview.read_packet(io.BytesIO(data))
        for n, size in ((0, 0), (preview.MAX_INFO+1, 0), (3, preview.MAX_FRAME+1)):
            with self.assertRaises(ValueError):
                preview.read_packet(io.BytesIO(preview.HEADER.pack(n, size)))


class ViewerTests(unittest.TestCase):
    def setUp(self):
        self.server = viewer.LocalViewer((viewer.HOST, 0), viewer.Handler)
        self.addCleanup(self.server.server_close)
        self.server.assets = viewer.assets()
        self.server.frames = Mock()
        self.server.frames.latest.return_value = (7, b"image", "")
        thread = threading.Thread(target=self.server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(self.server.shutdown)

    def request(self, path, method="GET", **headers):
        client = HTTPConnection(viewer.HOST, self.server.server_port, timeout=2)
        try:
            client.request(method, path, headers=headers)
            res = client.getresponse()
            return res.status, res.headers, res.read()
        finally:
            client.close()

    def test_frontend_uses_robot_canvas_and_shared_renderer(self):
        code, headers, page = self.request("/")
        self.assertEqual(code, 200)
        self.assertIn(b"data-onboard-view", page)
        self.assertIn(b'<canvas id="live"', page)
        self.assertIn(b'/viewer.css', page)
        self.assertNotIn(b'/voice.js', page)
        self.assertLess(page.index(b'/play.js'), page.index(b'/viewer.js'))
        self.assertEqual(headers["Permissions-Policy"], "camera=(), microphone=()")
        self.assertEqual(self.request("/play.js")[2], (viewer.WEB / "play.js").read_bytes())
        self.server.frames.latest.assert_not_called()

    def test_page_is_read_only_and_private(self):
        self.assertEqual(self.request("/api/game/start", "POST")[0], 405)
        self.assertEqual(self.request("/api/game/poll")[0], 404)
        self.assertEqual(self.request("/fah_start.bat")[0], 404)
        self.assertEqual(self.request("/frame")[0], 403)
        self.assertEqual(self.request("/", Host="example.org")[0], 403)
        headers = {"X-Xiaoxi-View": "1", "Sec-Fetch-Site": "cross-site"}
        self.assertEqual(self.request("/frame", **headers)[0], 403)
        self.server.frames.latest.assert_not_called()

    def test_only_read_next_frame_and_report_loss(self):
        headers = {"X-Xiaoxi-View": "1", "X-Frame-Number": "6"}
        code, result, content = self.request("/frame", **headers)
        self.assertEqual((code, content), (200, b"image"))
        self.assertEqual(result["X-Frame-Number"], "7")
        self.assertEqual(result["Cache-Control"], "no-store")
        self.server.frames.latest.assert_called_once_with(6)
        self.server.frames.latest.return_value = (8, None, "重新连接")
        code, result, content = self.request("/frame", **headers)
        self.assertEqual((code, content.decode()), (503, "重新连接"))


if __name__ == "__main__":
    unittest.main()
