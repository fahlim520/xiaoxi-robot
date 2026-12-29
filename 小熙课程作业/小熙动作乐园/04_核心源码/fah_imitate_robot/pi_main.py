"""只在 TonyPi 启动。自己的摄像头、麦克风、音箱和游戏循环，动作走原厂回环接口。"""
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import threading
import time
from types import SimpleNamespace

import fah_config as cfg
import fah_dialogue as talk
import fah_pose
import preview
from fah_audio import CACHE, PcOutput, VoiceBank
from fah_camera import CameraSource
from fah_game import Games
from fah_robot import TonyPiRPC
from fah_voice import VoiceHub


def configure():
    # 只接收启动器在本次会话传入的临时凭证。禁止读树莓派上其它应用的密钥。
    cfg.QWEN_API_KEY = ""
    cfg.MIRROR = False
    cfg.CAMERA_INDEX = 0
    fah_pose.MODEL = CACHE / "pose_landmarker_lite.task"
    fah_pose.FACE_MODEL = CACHE / "face_landmarker.task"


class OnboardVoice(VoiceHub):
    def _respond(self, text, during_speech, owner):
        words = talk.normalize(text)
        call = talk.WAKE.match(words)
        if call:
            words = words[call.end():]
        if (not during_speech and (call or self.dialog.stage != "sleep") and
                words in ("退出程序", "关闭程序", "退出机身版", "关闭机身版")):
            self.app.stopping.set()
            return None
        return super()._respond(text, during_speech, owner)


class Body:
    def __init__(self):
        self.robot = TonyPiRPC("127.0.0.1")
        # 原厂服务已经拥有串口。Games 只需一个状态表和动作时长目录。
        self.servo = SimpleNamespace(current={}, last_error="", simulate=False,
                                     action_dir="/home/pi/TonyPi/ActionGroups")
        self.mock_qwen = False
        self.busy = threading.Lock()
        self.pose_token = 0
        self.camera = preview.PairedCamera(CameraSource(mock=False))
        self.games = Games(self)
        self.voice = OnboardVoice(self, output=PcOutput())
        self.expires_at = 0
        self.tab = secrets.token_hex(12)
        self.owner = None
        self.stopping = threading.Event()
        self.last_health = 0
        self.missing_since = None
        self.prompted = False
        self.started = time.monotonic()
        self.ready = False
        self.display_voice = {}

    def refresh(self, value):
        ticket = value.get("ticket", "")
        expires = value.get("expires", 0)
        if not (isinstance(ticket, str) and ticket.startswith("st-") and
                isinstance(expires, (int, float)) and time.time() < expires <= time.time()+1820):
            return False
        cfg.QWEN_API_KEY = ticket
        self.expires_at = expires
        return True

    def expire(self):
        if cfg.QWEN_API_KEY and self.expires_at <= time.time() + 2:
            cfg.QWEN_API_KEY = ""
            self.expires_at = 0
            with self.voice.lock:
                if self.voice.dialog.stage == "chat":
                    self.voice._reset()
                    self.voice.dialog.enter("choose")
                    self.voice._say(talk.CHAT_LOCAL)

    def snapshot(self):
        frame = self.games.vision.latest()
        session = self.games.session
        state = session.state if session else {}
        return dict(ready=self.ready, uptime=int(time.monotonic()-self.started),
                    camera=bool(frame) and not self.camera.error, fps=frame.get("fps", 0),
                    people=frame.get("people", 0), mic=self.voice.mic.ready,
                    level=self.voice.mic.level, speaker=not bool(self.voice.speaker.error),
                    speaking=self.voice.speaker.speaking(), connected=not self.robot.error,
                    stage=self.voice.dialog.stage, mode=self.voice.dialog.mode,
                    active=bool(state.get("active")), phase=state.get("phase", "idle"),
                    commands=state.get("commands", 0), cloud=int(max(0, self.expires_at-time.time())),
                    error=(self.camera.error or self.games.vision.error or self.voice.mic.error
                           or self.voice.speaker.error or self.robot.error)[:140])

    def cancel(self):
        self.games.stop(self.owner)
        self.voice.release(self.tab)
        self.owner = None
        self.missing_since = None

    def tick(self):
        now = time.monotonic()
        self.expire()
        if not self.busy.locked() and now - self.last_health > 5:
            self.robot.status()
            self.last_health = now
        # 与电脑版相同的会话号和心跳约束，唯一的心跳来自这个进程。
        game = self.games.poll(self.owner)
        frame = game["pose"]
        active = game["game"]["active"]
        if not active:
            self.missing_since = None
        else:
            # 无人能通过声音叫停时，不再维持运动。短暂遮挡仍由原游戏自己处理。
            if not self.voice.mic.ready or self.camera.error or self.games.vision.error:
                self.cancel()
                return
            if frame.get("people") == 1:
                self.missing_since = None
            elif self.missing_since is None:
                self.missing_since = now
            elif now-self.missing_since > 20:
                self.cancel()
                return
        info = self.voice.poll(dict(tab=self.tab, id=self.owner, listen=True, sound=True))
        self.display_voice = {k: info[k] for k in (
            "stage", "mode", "ready", "level", "heard", "reply", "speaking", "error",
            "thinking", "settings") if k in info}
        if info.get("owner"):
            self.owner = info["owner"]
        elif not active:
            self.owner = None
        self.ready = bool(frame and self.voice.mic.ready and not self.robot.error and
                          not self.camera.error and not self.games.vision.error)
        if self.ready and not self.prompted:
            if self.voice.dialog.stage == "sleep" and not self.voice.speaker.speaking():
                self.voice._say("一起玩吧")
            self.prompted = True

    def serve(self, folder):
        preview.start(self, folder)
        # 仅当前 pi 用户可通过 Unix socket 查状态、续期或停止，不开放网络端口。
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as control:
            control.bind(str(folder / "control.sock"))
            control.listen(3)
            control.settimeout(.065)
            while not self.stopping.is_set():
                self.tick()
                try:
                    peer, _ = control.accept()
                except socket.timeout:
                    continue
                with peer:
                    peer.settimeout(.25)
                    try:
                        req = json.loads(peer.makefile("rb").readline(4097))
                        if not isinstance(req, dict):
                            continue
                        if req.get("action") == "refresh":
                            self.refresh(req)
                        peer.sendall(json.dumps(self.snapshot(), ensure_ascii=False).encode())
                    except (OSError, ValueError, TypeError):
                        continue

    def close(self):
        self.cancel()
        self.voice.close()
        self.games.close()
        self.camera.close()
        if self.busy.acquire(timeout=7):
            self.busy.release()
        cfg.QWEN_API_KEY = ""


def diagnose():
    """验证真实采集、姿态推理和语音模型，不启动动作会话。"""
    import numpy as np
    import sounddevice as sd
    from fah_audio import Recognizer
    configure()
    cam = CameraSource(mock=False)
    pose = fah_pose.PoseStream(cam)
    try:
        pose.watch()
        bank = VoiceBank()
        engine = Recognizer()
        sample = np.frombuffer(bank.render(["举起左手"]), dtype="<i2").astype("float32") / 32768
        test = np.interp(np.arange(0, len(sample), 1.5), np.arange(len(sample)), sample).astype("float32")
        text = engine.decode(test, False)
        with sd.RawInputStream(samplerate=16000, channels=1, blocksize=512, dtype="int16") as mic:
            data = mic.read(512)[0]
            PcOutput().play(bytes(4800), lambda: False)
        begin = time.monotonic()
        seen = set()
        while time.monotonic()-begin < 4 and not pose.error:
            pose.watch()
            frame = pose.latest()
            if frame:
                seen.add(frame["time"])
            time.sleep(.012)
        rpc = TonyPiRPC("127.0.0.1").status()
        errors = [e for e in (rpc, cam.error, pose.error) if e]
        print("摄像头和识别 %.1f 帧/秒，收音 %d 字节，语音样本 %s，控制板 %s" %
              (len(seen)/4, len(data), text, rpc or "在线"))
        if errors or cam.mock or not seen or not data or text != "举起左手":
            raise RuntimeError("；".join(errors) or "自检未通过")
    finally:
        cam.close()
        pose.close()


def main():
    configure()
    app = Body()
    try:
        def shutdown(*_):
            app.stopping.set()
        signal.signal(signal.SIGTERM, shutdown)
        signal.signal(signal.SIGINT, shutdown)
        app.serve(Path(os.environ["RUNTIME_DIRECTORY"]))
    finally:
        app.close()


if __name__ == "__main__":
    main()
