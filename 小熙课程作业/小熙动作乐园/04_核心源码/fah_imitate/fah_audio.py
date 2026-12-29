"""电脑端语音识别和放音。原始麦克风音频只存在于内存中。"""
import io
import json
import os
from pathlib import Path
import queue
import sys
import threading
import time
import wave

from fah_dialogue import WAKE, normalize

ROOT = Path(__file__).resolve().parent
CACHE = Path(os.getenv("FAH_VOICE_DIR", str(Path.home() / ".cache" / "fah-voice")))
KWS = "sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01"
INPUT_RATE = 16000
BLOCK = 512
OUTPUT_RATE = 24000
KWS_PARTS = {part: part + "-epoch-99-avg-1-chunk-16-left-64.int8.onnx"
             for part in ("encoder", "decoder", "joiner")}


def add_runtime(subdir):
    path = str(CACHE / subdir)
    if path not in sys.path:
        sys.path.insert(0, path)


class Recognizer:
    """静音分句，短唤醒词另用拼音模型核实，防止「小熙」被转写成同音字。"""
    def __init__(self):
        add_runtime("runtime")
        import numpy as np
        import sherpa_onnx as so
        self.np = np
        self.peak = 0.
        k = CACHE / KWS
        if not all(p.is_file() for p in (CACHE / "model.int8.onnx", CACHE / "tokens.txt",
                                         CACHE / "silero_vad.onnx", k / "tokens.txt",
                                         *(k / name for name in KWS_PARTS.values()))):
            raise FileNotFoundError("本地识别模型未安装")
        self.kws = so.KeywordSpotter(
            tokens=str(k / "tokens.txt"), keywords_file=str(ROOT / "fah_wake.txt"),
            keywords_score=1.5, keywords_threshold=.23, num_threads=1,
            **{part: str(k / file) for part, file in KWS_PARTS.items()})
        self.asr = so.OfflineRecognizer.from_sense_voice(
            model=str(CACHE / "model.int8.onnx"), tokens=str(CACHE / "tokens.txt"),
            num_threads=3, language="zh", use_itn=True)
        cfg = so.VadModelConfig()
        cfg.silero_vad.model = str(CACHE / "silero_vad.onnx")
        cfg.silero_vad.threshold = .40
        cfg.silero_vad.min_silence_duration = .38
        cfg.silero_vad.min_speech_duration = .12
        cfg.silero_vad.max_speech_duration = 6
        cfg.sample_rate = INPUT_RATE
        self.vad = so.VoiceActivityDetector(cfg, buffer_size_in_seconds=12)

    def is_wake(self, samples):
        stream = self.kws.create_stream()
        stream.accept_waveform(INPUT_RATE, self.np.pad(samples, (4800, 9000)))
        while self.kws.is_ready(stream):
            self.kws.decode_stream(stream)
            if self.kws.get_result(stream):
                return True
        return False

    def decode(self, samples, asleep):
        stream = self.asr.create_stream()
        stream.accept_waveform(INPUT_RATE, samples)
        self.asr.decode_stream(stream)
        text = normalize(stream.result.text)
        if asleep and not WAKE.match(text):
            if len(samples) > 3 * INPUT_RATE or not self.is_wake(samples):
                return ""
            # 只有拼音匹配时，只唤醒，不能借猜测的文字选择动作。
            return "小熙"
        return text

    def reset(self):
        self.vad.reset()
        self.peak = 0.

    def accept(self, pcm, asleep):
        audio = self.np.frombuffer(pcm, dtype="<i2").astype("float32")
        # 只放大送入识别器的轻声语音。遇到响声立即限幅，随后缓慢回升。
        self.peak = max(.965 * self.peak, float(self.np.max(self.np.abs(audio))))
        gain = min(24., 25000 / max(1., self.peak))
        audio *= gain / 32768
        self.vad.accept_waveform(audio)
        if not self.vad.empty():
            samples = self.vad.front.samples
            self.vad.pop()
            return self.decode(samples, asleep)
        return ""


class Mic:
    """只在当前游戏页面处于前台时打开默认输入设备。"""
    def __init__(self, listening, asleep, speaking, receive):
        self.listening, self.asleep = listening, asleep
        self.speaking, self.receive = speaking, receive
        self.ready = False
        self.error = ""
        self.level = 0
        self.closing = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True, name="fah-pc-mic")

    def run(self):
        engine = None
        while not self.closing.is_set():
            if not self.listening():
                self.closing.wait(.12)
                continue
            try:
                add_runtime("runtime")
                import sounddevice as sd
                if engine is None:
                    engine = Recognizer()
                if not self.listening():
                    continue
                with sd.RawInputStream(samplerate=INPUT_RATE, blocksize=BLOCK, channels=1,
                                       dtype="int16") as mic:
                    self.error = ""
                    self.ready = True
                    echo = None
                    while self.listening() and not self.closing.is_set():
                        pcm, dropped = mic.read(BLOCK)
                        busy = self.speaking()
                        if dropped or busy != echo:
                            engine.reset()
                            echo = busy
                        # 播报期间只接受停止和暂停，不让小熙把自己的回答当作选项。
                        if busy and self.asleep():
                            continue
                        text = engine.accept(pcm, self.asleep())
                        self.level = min(100, int(engine.peak / 36))
                        if text and self.listening():
                            self.receive(text, busy)
            except (ImportError, FileNotFoundError):
                self.error = "请先在电脑运行 fah_voice_setup.py 安装语音组件"
            except Exception as exc:
                self.error = "麦克风或识别模型不可用，正在重试（%s）" % type(exc).__name__
            finally:
                self.ready = False
                self.level = 0
            if self.error:
                self.closing.wait(3)

    def close(self):
        self.closing.set()
        if self.thread.is_alive():
            self.thread.join(timeout=1)


class VoiceBank:
    """按时间表取本地预合成音频，所有播放设备共用同一份音色、音量。"""
    def __init__(self):
        add_runtime("runtime")
        import av
        import numpy as np
        self.clips = {}
        file = ROOT / "web" / "boy"
        cues = json.loads(file.with_suffix(".json").read_text("utf8"))
        with av.open(str(file.with_suffix(".mp3"))) as audio:
            samples = np.concatenate([f.to_ndarray().reshape(-1) for f in audio.decode(audio=0)])
        pcm = (np.clip(samples*1.5, -1, 1)*32767).astype("<i2")
        for label, (offset, length) in cues.items():
            start = round(offset * OUTPUT_RATE)
            self.clips[label] = pcm[start:start+round(length*OUTPUT_RATE)].tobytes()

    def render(self, words):
        return bytes(2*int(OUTPUT_RATE*.075)).join(self.clips[w] for w in words)


class PcOutput:
    def play(self, pcm, cancelled):
        import sounddevice as sd
        with sd.RawOutputStream(samplerate=OUTPUT_RATE, channels=1, dtype="int16") as out:
            for pos in range(0, len(pcm), 1920):
                if cancelled():
                    out.abort()
                    return
                out.write(pcm[pos:pos+1920])

    def close(self):
        pass


class RobotOutput:
    """已信任的 TonyPi 主机。只给原厂 aplay 的标准输入送 WAV，不写远程文件。"""
    def __init__(self, address):
        self.address = address
        self.client = None

    def connect(self):
        if self.client and self.client.get_transport() and self.client.get_transport().is_active():
            return self.client
        self.close()
        add_runtime("ssh")
        import paramiko
        client = paramiko.SSHClient()
        client.load_system_host_keys(str(Path.home() / ".ssh" / "known_hosts"))
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        try:
            client.connect(self.address, username=os.getenv("ROBOT_USER", "pi"),
                           password=os.getenv("ROBOT_PASS"), look_for_keys=True, allow_agent=False,
                           timeout=3, banner_timeout=4, auth_timeout=4)
        except Exception:
            client.close()
            raise
        self.client = client
        return client

    def play(self, pcm, cancelled):
        client = self.connect()
        if cancelled():
            return
        audio = io.BytesIO()
        with wave.open(audio, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(OUTPUT_RATE)
            wav.writeframes(pcm)
        data = audio.getvalue()
        # 短缓冲，便于暂停时及时切断声音。每句话独立结束，不重放超时的语音。
        channel = client.get_transport().open_session(timeout=3)
        try:
            channel.settimeout(3)
            channel.exec_command("aplay -q -t wav -")
            start = time.monotonic()
            for pos in range(0, len(data), 3840):
                if cancelled():
                    return
                channel.sendall(data[pos:pos+3840])
                while time.monotonic() - start < pos/(OUTPUT_RATE*2) - .18:
                    if cancelled():
                        return
                    time.sleep(.03)
            channel.shutdown_write()
            while not channel.exit_status_ready():
                if cancelled():
                    return
                if time.monotonic() - start > len(pcm)/(OUTPUT_RATE*2) + 3:
                    raise TimeoutError("aplay")
                time.sleep(.03)
            if channel.recv_exit_status() != 0:
                raise RuntimeError("aplay")
        finally:
            channel.close()

    def close(self):
        if self.client:
            self.client.close()
            self.client = None


class Speaker:
    def __init__(self, output):
        self.output = output
        self.jobs = queue.Queue(maxsize=6)
        self.generation = 0
        self.error = ""
        self.busy = False
        self.quiet_at = 0
        self.closed = False
        self.thread = threading.Thread(target=self.run, name="fah-speech", daemon=True)
        self.thread.start()

    def speaking(self):
        return self.busy or not self.jobs.empty() or time.monotonic() < self.quiet_at

    def stop(self):
        self.generation += 1
        while True:
            try:
                self.jobs.get_nowait()
            except queue.Empty:
                break

    def say(self, *words):
        self.enqueue(words)

    def enqueue(self, payload):
        if self.jobs.full():
            self.stop()
        self.jobs.put_nowait((self.generation, payload))

    def run(self):
        bank = None
        while not self.closed:
            try:
                version, payload = self.jobs.get(timeout=.2)
            except queue.Empty:
                continue
            self.busy = True
            def cancelled():
                return version != self.generation or self.closed
            try:
                if isinstance(payload, bytes):
                    import numpy as np
                    data = np.frombuffer(payload, dtype="<i2")
                    pcm = np.clip(data * 1.5, -32768, 32767).astype("<i2").tobytes()
                else:
                    if bank is None:
                        bank = VoiceBank()
                    pcm = bank.render(payload)
                if not cancelled():
                    self.output.play(pcm, cancelled)
                    self.error = ""
            except Exception as exc:
                target = "电脑扬声器" if isinstance(self.output, PcOutput) else "机器人扬声器，请检查 SSH 和音频输出"
                self.error = "无法播放到%s（%s）" % (target, type(exc).__name__)
                self.output.close()
            finally:
                self.quiet_at = time.monotonic() + .18
                self.busy = False

    def close(self):
        self.closed = True
        self.stop()
        self.thread.join(timeout=1)
        self.output.close()
