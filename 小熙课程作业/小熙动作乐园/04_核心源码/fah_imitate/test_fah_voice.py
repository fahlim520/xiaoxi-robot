"""离线语音交互回归测试。没有麦克风、摄像头和机器人也能运行。"""
import io
import json
import sys
import threading
import time
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import Mock, patch

import fah_cloud
import fah_dialogue as talk
from fah_audio import OUTPUT_RATE, ROOT, RobotOutput, VoiceBank
from fah_main import parse_args
from fah_moves import ARM_TASKS, HEAD_TASKS, POSES, PRAISE, praise_for_round
from fah_voice import VoiceHub


class Conversation(unittest.TestCase):
    def setUp(self):
        self.d = talk.Dialogue()

    def say(self, *lines):
        for words in lines:
            reply = self.d.answer(words)
            self.assertIsNotNone(reply, words)
        return reply

    def test_idle_requires_wake(self):
        for text in ("开始", "跟我学", "确认走路", "请小朋友说小熙", "换个游戏"):
            self.assertIsNone(self.d.answer(text))
        self.assertEqual(self.say("你好，小溪！").words, talk.MENU)
        self.assertEqual(self.d.stage, "choose")

    def test_mirror(self):
        self.say("小西小西", "你来学我", "不用，就动手和头")
        for text in ("还没准备好", "不知道", "能不能开始", "别开始"):
            self.assertIsNone(self.say(text).start)
        options = self.say("准备好啦").start
        self.assertEqual(options["mode"], "mirror")
        self.assertTrue(options["head"])
        self.assertFalse(options["walk"])

    def test_copy_can_switch_and_pause(self):
        options = self.say("小熙", "我想跟你学", "兩個動作", "开始挑战").start
        self.assertEqual((options["level"], options["mode"]), (2, "copy"))
        self.assertFalse(options["ai"] or options["walk"])
        self.assertTrue(self.say("下一题").next_question)
        self.assertTrue(self.say("暂停").stop)
        self.assertIsNone(self.say("继续").start)
        self.assertEqual(self.say("好了").start, options)
        self.assertTrue(self.say("换个游戏").stop)
        options = self.say("第一个", "只动手", "可以").start
        self.assertEqual(options["mode"], "mirror")
        self.assertFalse(options["head"] or options["walk"])
        self.assertTrue(self.say("小熙，停止").stop)
        self.assertEqual(self.d.stage, "sleep")

    def test_walk_needs_explicit_second_confirmation(self):
        self.say("小熙", "魔法镜子")
        self.assertIsNone(self.say("确认走路").start)
        for words in ("准备好了", "走吧", "开始", "他说确认走路"):
            self.assertIsNone(self.say(words).start)
        self.assertIsNone(self.d.answer("确认走路", interrupt_only=True))
        self.assertTrue(self.say("确认走路").start["walk"])
        self.say("暂停", "继续")
        self.assertIsNone(self.say("好").start)
        self.assertFalse(self.say("我不想走路", "开始").start["walk"])

    def test_stop_homophone_during_speech(self):
        self.assertIsNone(self.d.answer("消息停止"))
        self.say("小熙", "跟我学", "一个", "开始")
        self.assertTrue(self.d.answer("消息停止", interrupt_only=True).stop)
        self.assertEqual(self.d.stage, "sleep")

    def test_timeout_and_echo(self):
        self.say("小熙", "第一个", "一起走路")
        self.d.deadline = time.monotonic() - 1
        self.assertIsNone(self.d.answer("确认走路"))
        self.assertEqual(self.d.stage, "sleep")
        self.say("你好小熙", "跟我学", "一个", "准备好了")
        for phrase in (*talk.PROMPTS, "先休息一下吧", "开始", "换个游戏"):
            self.assertIsNone(self.d.answer(phrase, interrupt_only=True))
        self.assertTrue(self.d.answer("小熙，停止", interrupt_only=True).stop)

    def test_chat_has_no_control_authority(self):
        self.assertIsNone(self.d.answer("聊聊天"))
        self.assertEqual(self.say("小熙，我想聊聊天").words, talk.CHAT)
        for phrase in ("你最爱吃什么", "一起走路", "确认走路", "开始游戏", "让机器人向前走"):
            reply = self.say(phrase)
            self.assertIsNone(reply.start)
            self.assertEqual(reply.chat_text, phrase)
        self.assertIsNone(self.d.answer("跟我学", interrupt_only=True))
        self.assertEqual(self.say("我想玩跟我学").words, talk.COPY)
        self.assertEqual(self.d.stage, "setup")
        self.assertFalse(self.d.walk)

    def test_score_based_praise(self):
        used = set()
        self.assertEqual(praise_for_round(3, used, [90, 93, 98]), talk.BONUS[0])
        self.assertNotIn(praise_for_round(3, used, [90, 93, 98, 92]), talk.BONUS)
        self.assertEqual(praise_for_round(2, used, [61, 62]), talk.BONUS[1])


class OfflineSession(unittest.TestCase):
    TAB = "one-window-id"

    def setUp(self):
        self.app = SimpleNamespace(robot=None, games=Mock(session=None))
        with patch("fah_voice.Mic"), patch("fah_voice.Speaker"):
            self.hub = VoiceHub(self.app, test=True)
        self.addCleanup(self.hub.close)

    def poll(self, *words, **options):
        state = self.hub.poll(dict(tab=self.TAB, listen=True, **options))
        for text in words:
            self.hub._heard(text, False)
            state = self.hub.poll(dict(tab=self.TAB, listen=True, **options))
        return state

    def test_mic_owner_and_expiry(self):
        self.assertFalse(self.hub.listening())
        self.poll("小熙")
        self.assertTrue(self.hub.listening())
        other = {"tab": "other-window-id", "listen": True}
        self.assertTrue(self.hub.poll(other)["other"])
        self.hub.release(other["tab"])
        self.assertTrue(self.hub.listening())
        self.hub.expires = time.monotonic() - 1
        self.assertFalse(self.hub.listening())
        self.assertEqual(self.hub.poll(other)["stage"], "sleep")
        self.hub.release(other["tab"])
        self.assertFalse(self.hub.listening())

    def test_trial_has_no_hardware(self):
        data = self.poll("小熙", "第二个", "两个", "开始")
        self.assertIn("pose", data)
        self.assertEqual(len(self.hub.example), 2)
        self.assertIn("example", self.poll("下一题"))
        self.assertEqual(self.poll("换个游戏", "镜子", "走路", "确认走路")["stage"], "playing")
        self.assertEqual(self.poll("停止")["stage"], "sleep")
        self.app.games.start.assert_not_called()
        self.app.games.stop.assert_not_called()
        self.app.robot = Mock()
        with self.assertRaises(ValueError):
            VoiceHub(self.app, test=True)

    def test_stale_audio_and_muting(self):
        self.poll("小熙", "魔法镜子", "只动手")
        self.hub.events.append((time.monotonic() - 5, "开始", False))
        self.assertEqual(self.poll()["stage"], "confirm")
        self.hub.poll(dict(tab=self.TAB, listen=False))
        self.assertFalse(self.hub.listening())
        self.hub._heard("开始", False)
        self.assertEqual(self.poll()["stage"], "sleep")
        self.poll("小熙", preview="turn")
        self.assertFalse(self.hub.listening())

    @patch("fah_voice.cfg.QWEN_API_KEY", "test-only")
    def test_only_explicit_chat_and_no_private_content(self):
        with patch("fah_cloud.generate_reply") as generate:
            self.poll("小熙", "今天吃什么", "魔法镜子", "只动手", "开始", "停止")
            self.poll("小熙", "聊天")
            state = self.poll("我的电话号码是一二三四五六")
            self.assertEqual(state["reply"], talk.CHAT_PRIVATE)
            self.assertFalse(state["heard"])
            self.assertEqual(self.poll("有人欺负我")["reply"], talk.CHAT_CARE)
            generate.assert_not_called()

    @patch("fah_voice.cfg.QWEN_API_KEY", "test-only")
    def test_game_switch_cancels_pending_chat(self):
        started, release = threading.Event(), threading.Event()
        def delayed(*args):
            started.set()
            release.wait(2)
            return "迟到的消息", b"old-audio"
        with patch("fah_cloud.chat", side_effect=delayed):
            self.assertTrue(self.poll("小熙", "聊天", "你喜欢猫吗")["thinking"])
            self.assertTrue(started.wait(1))
            try:
                current = self.poll("换个游戏")
                self.assertEqual(current["stage"], "choose")
                self.assertFalse(current["thinking"])
            finally:
                release.set()
            for thread in threading.enumerate():
                if thread.name == "fah-dialogue":
                    thread.join(1)
            self.hub.speaker.enqueue.assert_not_called()
            self.assertIn(self.poll()["reply"], talk.GREETINGS)

    @patch("fah_voice.cfg.QWEN_API_KEY", "test-only")
    def test_memory_cleared_on_stop_and_timeout_fallback(self):
        with patch("fah_cloud.chat", return_value=("我喜欢小兔子", b"pcm")) as model:
            self.poll("小熙", "聊聊天")
            for question in ("你喜欢什么动物", "它爱吃什么"):
                self.poll(question)
                for thread in threading.enumerate():
                    if thread.name == "fah-dialogue":
                        thread.join(1)
            self.assertEqual(model.call_args.args[1], [("你喜欢什么动物", "我喜欢小兔子")])
            self.assertEqual(self.hub.speaker.enqueue.call_count, 2)
            self.hub.pending = object()
            self.hub.chat_until = time.monotonic() - 1
            self.assertEqual(self.poll()["reply"], talk.CHAT_FAIL)
            self.poll("停止")
            self.assertFalse(self.hub.history)
            self.app.games.start.assert_not_called()

    def test_real_start_requires_working_camera_and_calls_existing_game(self):
        self.hub.test = False
        self.app.camera = SimpleNamespace(mock=False, error="没画面")
        self.app.robot = SimpleNamespace(error="")
        self.hub.speaker.error = ""
        self.app.games.start.return_value = (200, {"id":"test-session"})
        self.assertEqual(self.poll("小熙", "魔法镜子", "只动手", "开始")["reply"], talk.NO_CAMERA)
        self.app.games.start.assert_not_called()
        self.app.camera.error = ""
        self.assertEqual(self.poll("开始")["owner"], "test-session")
        self.app.games.start.assert_called_once_with(self.hub.dialog.options())
        self.poll("停止", id="test-session")
        self.app.games.stop.assert_called_once_with("test-session")

    def test_trial_cli_excludes_check_and_robot(self):
        with patch.object(sys, "argv", ["fah_main.py", "--voice-test"]):
            args = parse_args()
            self.assertEqual(args.host, "127.0.0.1")
            self.assertTrue(args.mock)
        for forbidden in (["--robot", "fake"], ["--check"], ["--pc-camera"]):
            with patch.object(sys, "argv", ["fah_main.py", "--voice-test", *forbidden]), \
                    patch.object(sys, "stderr", io.StringIO()), self.assertRaises(SystemExit):
                parse_args()


class Playback(unittest.TestCase):
    def test_prompts_and_game_clips(self):
        files = ROOT / "web"
        clips = json.loads((files / "boy.json").read_text("utf8"))
        required = set(talk.PROMPTS)
        required.update(json.loads((files / "speech.json").read_text("utf8")))
        required.update(POSES[a][0] for a in ARM_TASKS + HEAD_TASKS)
        required.update(s for group in PRAISE for s in group)
        required.update("平均%d分" % n for n in range(101))
        required.update(("看镜头，放下手", "开始跟随", "轮到你啦", "五轮挑战完成", "给自己鼓鼓掌吧"))
        self.assertFalse(required.difference(clips))
        try:
            bank = VoiceBank()
        except ImportError:
            self.skipTest("解码检查需要 av 和 numpy")
        for name, (_, seconds) in clips.items():
            pcm = bank.render([name])
            self.assertAlmostEqual(len(pcm) / (2 * OUTPUT_RATE), seconds, delta=.015, msg=name)
            self.assertTrue(any(pcm))

    def test_robot_output_sends_only_wav_to_fixed_player(self):
        output = RobotOutput("fake")
        output.connect = Mock()
        ch = output.connect().get_transport().open_session()
        ch.exit_status_ready.return_value = True
        ch.recv_exit_status.return_value = 0
        pcm = bytes(6500)
        output.play(pcm, lambda: False)
        ch.exec_command.assert_called_once_with("aplay -q -t wav -")
        stream = io.BytesIO(b"".join(call.args[0] for call in ch.sendall.call_args_list))
        with wave.open(stream, "rb") as wav:
            self.assertEqual((wav.getnchannels(), wav.getframerate()), (1, OUTPUT_RATE))
            self.assertEqual(wav.readframes(wav.getnframes()), pcm)
        ch.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
