"""离线回归。摄像头、麦克风、原厂端口和云接口均不接触真实设备。"""
import io
import json
import tarfile
import time
import unittest
from unittest.mock import Mock, patch

import launch
import pi_main as pi
from fah_moves import HOME


class RobotSession(unittest.TestCase):
    def setUp(self):
        patches = [
            patch.object(pi, "TonyPiRPC"), patch.object(pi, "CameraSource"),
            patch("fah_voice.Mic"), patch("fah_voice.Speaker"), patch("fah_game.PoseStream"),
            patch.object(pi.cfg, "QWEN_API_KEY", ""),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        self.app = pi.Body()
        self.addCleanup(self.app.close)
        self.app.camera.mock = False
        self.app.camera.error = self.app.robot.error = self.app.voice.speaker.error = ""
        self.app.robot.status.return_value = ""
        self.app.voice.mic.ready = True
        self.app.voice.mic.level = 0
        self.app.voice.mic.error = ""
        self.app.voice.speaker.speaking.return_value = False
        vision = self.app.games.vision
        vision.error = ""
        vision.latest.side_effect = lambda: dict(people=1, fps=18, time=time.monotonic(),
                                                 arms=HOME[:4], body=[0, .3, .75, 0], face=[0, 0])
        self.app.tick()

    def say(self, *lines):
        for line in lines:
            self.app.voice._heard(line, False)
            self.app.tick()

    def wait_for(self, phase):
        start = time.monotonic()
        while time.monotonic() - start < 4:
            self.app.tick()
            if self.app.games.session.state["phase"] == phase:
                return
            time.sleep(.05)
        self.fail(str(self.app.games.session.state))

    def test_no_web_or_desktop_needed(self):
        self.say("确认走路", "开始")
        self.assertIsNone(self.app.games.session)
        self.say("你好小熙", "魔法镜子", "只动手", "准备好了")
        self.wait_for("mirror")
        self.assertTrue(self.app.games.session.connected.is_set())
        self.assertEqual(self.app.games.session.id, self.app.owner)
        self.assertFalse(self.app.games.session.walk)
        self.say("停止")
        self.wait_for("stop")
        self.assertEqual(self.app.voice.dialog.stage, "sleep")

    def test_quiz_and_mic_failure(self):
        self.say("小熙", "跟我学", "一个", "开始")
        self.wait_for("demo")
        self.assertTrue(self.app.robot.bus_servo_set_position.called)
        self.app.voice.mic.ready = False
        self.app.tick()
        self.assertTrue(self.app.games.session.cancel.is_set())
        self.assertIsNone(self.app.owner)

    def test_walk_requires_separate_confirmation(self):
        self.say("小熙", "魔法镜子", "一起走路", "准备好了")
        self.assertIsNone(self.app.games.session)
        self.say("确认走路")
        self.assertTrue(self.app.games.session.walk)
        self.say("停止")
        self.wait_for("stop")
        self.app.robot.play_once.assert_not_called()

    def test_only_a_wake_session_can_exit(self):
        self.say("退出程序")
        self.assertFalse(self.app.stopping.is_set())
        self.say("小熙", "关闭程序")
        self.assertTrue(self.app.stopping.is_set())

    def test_token_lifetime_and_redaction(self):
        self.assertFalse(self.app.refresh(dict(ticket="long-lived", expires=time.time()+300)))
        self.assertTrue(self.app.refresh(dict(ticket="st-sample", expires=time.time()+120)))
        self.assertNotIn("st-sample", json.dumps(self.app.snapshot()))
        self.app.expires_at = time.time()-3
        self.app.tick()
        self.assertFalse(pi.cfg.QWEN_API_KEY)
        self.assertTrue(self.app.ready)


class Packaging(unittest.TestCase):
    def test_allowlist(self):
        packet = launch.package()
        with tarfile.open(fileobj=io.BytesIO(packet), mode="r:gz") as archive:
            names = archive.getnames()
            self.assertEqual(len(names), len(set(names)))
            self.assertIn("pi_main.py", names)
            self.assertIn("preview.py", names)
            self.assertIn("web/boy.mp3", names)
            self.assertTrue(all(item.isfile() for item in archive))
            self.assertTrue(all(path.endswith((".py", ".json", ".txt", ".mp3")) for path in names))
            self.assertFalse(set(names) & {"launch.py", "viewer.py", "fah_web.py", "fah_start.bat"})

    def test_temporary_ticket_only_over_stdin(self):
        with patch.object(launch, "run", return_value="{}") as run:
            launch.query(Mock(), {"ticket": "st-test", "expires": 123})
            self.assertNotIn("st-test", run.call_args.args[1])
            self.assertIn(b"st-test", run.call_args.args[2])


if __name__ == "__main__":
    unittest.main()
