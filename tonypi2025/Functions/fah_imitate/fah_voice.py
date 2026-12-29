"""前台网页持有语音会话。语音和按钮共用 Games，语音不能自行维持游戏心跳。"""
from collections import deque
import secrets
import threading
import time

import fah_cloud
import fah_config as cfg
import fah_dialogue as talk
from fah_audio import Mic, PcOutput, RobotOutput, Speaker
from fah_game import HEARTBEAT
from fah_moves import POSES, make_quiz


class VoiceHub:
    def __init__(self, app, test=False, output=None):
        self.app = app
        self.test = test
        if test and app.robot is not None:
            raise ValueError("本机语音测试不能连接机器人")
        self.dialog = talk.Dialogue()
        self.lock = threading.Lock()
        self.tab = ""
        self.expires = 0
        self.enabled = self.sound = True
        self.heard = self.reply = ""
        self.questions = []
        self.sample_at = 0
        self.speech_key = None
        self.ready_at = 0
        self.events = deque(maxlen=3)
        self.history = deque(maxlen=3)
        self.pending = None
        self.last_menu = ""
        self.speaker = Speaker(output or (PcOutput() if test else RobotOutput(app.robot.address)))
        self.mic = Mic(self.listening, lambda: self.dialog.stage == "sleep",
                       self.speaker.speaking, self._heard)
        self.mic.thread.start()

    def listening(self):
        return self.enabled and time.monotonic() < self.expires

    def _heard(self, text, during_speech):
        with self.lock:
            if self.listening():
                self.events.append((time.monotonic(), text, during_speech))

    def _reset(self):
        self._forget()
        self.dialog.reset()
        self.questions = []
        self.heard = self.reply = ""
        self.events.clear()
        self.speaker.stop()
        self.speech_key = None
        self.ready_at = 0

    def release(self, tab):
        with self.lock:
            if self.tab == tab:
                self.expires = 0
                self.tab = ""
                self._reset()

    def close(self):
        self.expires = 0
        with self.lock:
            self._forget()
        self.mic.close()
        self.speaker.close()

    def _forget(self):
        self.pending = None
        self.history.clear()

    def _chat(self, text):
        """在独立线程调用云服务。机器人游戏的心跳和停止不等云端。"""
        if self.pending:
            return
        safe_reply = fah_cloud.local_reply(text)
        if safe_reply:
            self.heard = ""
            self._say(safe_reply, replace=True)
            return
        token = object()
        self.pending = token
        self.chat_until = time.monotonic() + 5.2
        history, sound = list(self.history), self.sound
        self.reply = "让我想想…"

        def cancelled():
            return self.pending is not token or not self.listening() or time.monotonic() >= self.chat_until

        def worker():
            try:
                answer, audio = fah_cloud.chat(text, history, sound, cancelled)
            except Exception as exc:
                print("[chat] 暂用本地回复", type(exc).__name__)
                answer, audio = talk.CHAT_FAIL, None
            with self.lock:
                if cancelled():
                    return
                self.pending = None
                if answer in talk.PROMPTS and audio is None:
                    self._say(answer, replace=True)
                    return
                self.history.append((text, answer))
                self.reply = answer
                if self.sound and audio:
                    self.speaker.enqueue(audio)

        threading.Thread(target=worker, name="fah-dialogue", daemon=True).start()

    def _say(self, *words, replace=False):
        if words == (talk.MENU,):
            self.last_menu = secrets.choice([line for line in talk.GREETINGS if line != self.last_menu])
            words = (self.last_menu,)
        self.reply = " ".join(words)
        if replace:
            self.speaker.stop()
        if self.sound:
            self.speaker.say(*words)

    def _try_question(self, first):
        if not self.questions:
            self.questions = make_quiz(self.dialog.level, self.dialog.head, False)[0]
        tasks = self.questions.pop(0)
        self.example = [POSES[t] for t in tasks]
        intro = talk.TEST_COPY if first else talk.TEST_MORE
        self.sample_at = time.monotonic()
        self._say(intro, *(item[0] for item in self.example), replace=True)

    def _start(self, options):
        if self.test:
            if options["mode"] == "copy":
                self._try_question(True)
            else:
                self._say(talk.TEST_MIRROR, replace=True)
            return None
        if self.app.camera.error or self.app.camera.mock:
            self._say(talk.NO_CAMERA, replace=True)
        elif self.app.robot.error or self.speaker.error:
            self._say(talk.FAILED, replace=True)
        else:
            status, result = self.app.games.start(options)
            if status == 200:
                self.speaker.stop()
                self.reply = "请面向电脑摄像头，双手自然放下"
                self.speech_key = None
                return result["id"]
            self._say(talk.FAILED, replace=True)
        self.dialog.enter("confirm")
        return None

    def _respond(self, text, during_speech, owner):
        reply = self.dialog.answer(text, interrupt_only=during_speech)
        if reply is None:
            return None
        if not reply.chat_text:
            self._forget()
        elif self.pending:
            return None
        self.heard = "小熙" if self.dialog.stage == "choose" and talk.WAKE.match(text) else text[:30]
        if reply.stop:
            if owner and not self.test:
                self.app.games.stop(owner)
            self.questions = []
            self.speech_key = None
        if reply.chat_text:
            self._chat(reply.chat_text)
            return None
        if reply.words == talk.CHAT and not cfg.QWEN_API_KEY:
            reply = self.dialog.enter("choose", talk.CHAT_LOCAL)
        if reply.start:
            return self._start(reply.start)
        if reply.next_question:
            if self.test:
                self._try_question(False)
        elif reply.words:
            self._say(reply.words, replace=True)
        return None

    def _game_audio(self, session):
        """读游戏的实际阶段，只播一次，手动开始的游戏也从机器人发声。"""
        g = session.state
        phase = g["phase"]
        key = (session.id, phase, g.get("round"), g.get("step"))
        if key == self.speech_key or session.mode == "manual":
            return
        if g["active"] and self.dialog.stage != "playing":
            if session.cancel.is_set():
                return
            self.dialog.mode = session.mode
            self.dialog.head = session.head
            self.dialog.walk = session.walk
            self.dialog.level = session.level
            self.dialog.enter("playing")
        if phase == "ready":
            if not self.ready_at:
                self.ready_at = time.monotonic()
            if time.monotonic() - self.ready_at < .8:
                return
            self._say("看镜头，放下手")
        else:
            self.ready_at = 0
        if phase == "mirror":
            if not self.speech_key or self.speech_key[:2] != (session.id, "mirror"):
                self._say("开始跟随")
        elif phase in ("demo", "reward"):
            self._say(g["title"])
        elif phase == "try":
            self._say("轮到你啦" if g.get("step") == 1 else g["title"])
        elif phase == "finish":
            self.dialog.enter("again")
            self._say("五轮挑战完成", "平均%d分" % g["average"], "给自己鼓鼓掌吧", talk.AGAIN)
        elif phase in ("stop", "error") and self.dialog.stage == "playing":
            self._reset()
            if phase == "error":
                self._say(talk.FAILED)
        elif phase in ("wait", "gait", "settle", "reconnect"):
            return
        self.speech_key = key

    def poll(self, params):
        tab = params.get("tab")
        if not isinstance(tab, str) or not 12 <= len(tab) <= 80:
            return None
        now = time.monotonic()
        owner = params.get("id")
        with self.lock:
            if now >= self.expires:
                self._reset()
                self.tab = tab
            if not secrets.compare_digest(self.tab.encode(), tab.encode()):
                return {"other": True, "test": self.test}
            self.expires = now + HEARTBEAT
            enabled = params.get("listen") is True and not params.get("preview")
            sound = params.get("sound") is not False
            if not enabled and self.enabled:
                self._reset()
            if not sound and self.sound:
                self.speaker.stop()
            self.enabled, self.sound = bool(enabled), sound
            session = self.app.games.session
            owned = session and session.id == owner
            if session and session.state["active"] and not session.cancel.is_set() and self.dialog.stage == "chat":
                self._reset()
            if owned and not self.test:
                self._game_audio(session)
            if self.dialog.expired() or params.get("resetVoice") is True:
                self._reset()
            if self.pending and now >= self.chat_until:
                self.pending = None
                self._say(talk.CHAT_FAIL, replace=True)
            new_owner = None
            while self.events:
                when, text, echo = self.events.popleft()
                if now - when > 1.2 or not self.enabled:
                    continue
                if session and session.state["active"] and (not owned or session.mode == "manual"):
                    continue
                new_owner = self._respond(text, echo, owner)
                break
            state = dict(test=self.test, stage=self.dialog.stage, mode=self.dialog.mode,
                         ready=self.mic.ready, level=self.mic.level, heard=self.heard, reply=self.reply,
                         speaking=self.speaker.speaking(), error=self.mic.error or self.speaker.error,
                         thinking=bool(self.pending), settings=self.dialog.options())
            if new_owner:
                state["owner"] = new_owner
            if self.test and self.dialog.stage == "playing" and self.dialog.mode == "copy":
                index = int(max(0, now - self.sample_at) / 2) % len(self.example)
                state["example"], state["pose"] = self.example[index]
            return state
