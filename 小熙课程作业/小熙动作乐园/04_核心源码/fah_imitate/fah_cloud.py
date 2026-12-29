"""小熙聊天专用。只接收文字，返回一句台词与音频。这里没有设备控制接口。"""
import json
import re
import time
import urllib.request
import uuid

import fah_config as cfg
import fah_dialogue as talk

MODEL = "cosyvoice-v3-flash"
VOICE = "longjielidou_v3"
SERVICE = "wss://dashscope.aliyuncs.com/api-ws/v1/inference"
CHAT_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
PERSONA = (
    "你是小熙，一个爱笑、好奇、喜欢模仿动作的小男孩机器人。和一二年级小朋友说普通话。"
    "先直接回答，再偶尔问一个有趣的小问题。像好朋友一样说话，不挖苦，不每句都夸。"
    "每次只说一两句，合计不超过32个汉字，不用表情符号、括号、动作描述或列表。"
    "不索取和复述隐私，不要求保密，不提供危险、成人或不适合孩子的内容。"
    "遇到让孩子害怕或受伤的事请他找身边信任的大人。"
    "你只能说话，不能看到对方、执行指令或宣称已经做了动作。不要让孩子操作机器。"
    "游戏只有魔法镜子（小朋友做，你模仿）和跟我学（你示范，小朋友模仿得星星）。"
    "想玩时可以说游戏名。聊天不会改变游戏或控制机器人。"
)
PRIVATE = re.compile(r"姓名|我的名字叫|我叫|真名|电话|手机号|微信|邮箱|密码|住在|我家在|我家住|地址|"
                     r"学校|小学|幼儿园|几班|[零〇一二三四五六七八九幺\d]{5}|[A-Za-z]{5,}|@")
CARE = re.compile(r"自杀|自残|想死|不想活|打我|伤害|欺负|摸我|流血|受伤|着火|遇到危险")
UNSAFE = re.compile(r"自杀|自残|脱衣|色情|保密|私聊|秘密见面|跳楼|刀子|玩火|点火|"
                    r"确认走路|给我拍照|摄像头|https?|www|[<>\[\]{}]")


def local_reply(text):
    if CARE.search(text):
        return talk.CHAT_CARE
    if PRIVATE.search(text):
        return talk.CHAT_PRIVATE
    if UNSAFE.search(text) or len(text) > 72:
        return talk.CHAT_CARE
    return ""


def generate_reply(text, history, timeout):
    messages = [dict(role="system", content=PERSONA)]
    for user, answer in history[-3:]:
        messages.extend((dict(role="user", content=user), dict(role="assistant", content=answer)))
    messages.append(dict(role="user", content=text))
    data = dict(model="qwen-flash", messages=messages, enable_thinking=False,
                max_tokens=90, temperature=.85)
    req = urllib.request.Request(CHAT_URL, data=json.dumps(data).encode(), headers={
        "Content-Type": "application/json", "Authorization": "Bearer " + cfg.QWEN_API_KEY})
    # 当前电脑的系统代理会中断这个 HTTPS 连接。仅百炼对话请求直连。
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout) as resp:
        message = json.load(resp)["choices"][0]["message"]["content"].strip()
    if not message or len(message) > 64 or PRIVATE.search(message.replace("我叫小熙", "")) or UNSAFE.search(message):
        return ""
    return message


def synthesize(text, timeout=5, cancelled=lambda: False):
    """一个请求只合成一条短台词。使用已安装的 websocket-client，不落盘。"""
    import websocket
    deadline = time.monotonic() + timeout
    task = uuid.uuid4().hex

    def remaining():
        left = deadline - time.monotonic()
        if left <= 0 or cancelled():
            raise TimeoutError("语音合成已取消或超时")
        return left

    channel = websocket.create_connection(SERVICE, timeout=remaining(), redirect_limit=0,
                                          header={"Authorization": "Bearer " + cfg.QWEN_API_KEY})

    def send(action, payload):
        header = dict(action=action, task_id=task, streaming="duplex")
        channel.send(json.dumps(dict(header=header, payload=payload)))

    try:
        params = dict(text_type="PlainText", voice=VOICE, format="pcm", sample_rate=24000,
                      volume=50, rate=1.03, pitch=1.0)
        send("run-task", dict(task_group="audio", task="tts", function="SpeechSynthesizer",
                              model=MODEL, parameters=params, input={}))
        pcm = bytearray()
        while True:
            channel.settimeout(remaining())
            msg = channel.recv()
            if not msg:
                raise ConnectionError("语音合成连接已关闭")
            if isinstance(msg, bytes):
                pcm.extend(msg)
                if len(pcm) > 24 * 48000:
                    raise ValueError("语音过长")
                continue
            head = json.loads(msg)["header"]
            event = head["event"]
            if event == "task-started":
                remaining()
                send("continue-task", {"input": {"text": text}})
                send("finish-task", {"input": {}})
            elif event == "task-failed":
                raise RuntimeError("语音合成失败")
            elif event == "task-finished":
                if len(pcm) < 4800 or len(pcm) % 2:
                    raise ValueError("无有效语音")
                return bytes(pcm)
    finally:
        channel.close(timeout=.15)


def level_audio(pcm):
    """将云端人声调到和本地提示音相近的响度，并留出音量余量。"""
    import numpy as np
    samples = np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768
    voiced = np.flatnonzero(np.abs(samples) > .006)
    if len(voiced) < 200:
        raise ValueError("没有有效人声")
    samples = samples[max(0, voiced[0]-1200):voiced[-1]+1900]
    rms = np.sqrt(np.mean(samples*samples))
    return (.62 * 32767 * np.tanh(samples * min(3., .145 / rms) / .62)).astype("<i2").tobytes()


def chat(text, history, sound, cancelled):
    fallback = local_reply(text)
    if fallback:
        return fallback, None
    deadline = time.monotonic() + 5
    if cancelled() or not cfg.QWEN_API_KEY:
        return talk.CHAT_LOCAL, None
    answer = generate_reply(text, history, timeout=3.4)
    if not answer or cancelled():
        return talk.CHAT_FAIL, None
    if not sound:
        return answer, None
    audio = synthesize(answer, timeout=deadline-time.monotonic(), cancelled=cancelled)
    return answer, level_audio(audio)
