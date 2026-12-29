"""机身只读画面。相机只打开一次，按姿态时间戳配帧，预览不产生游戏心跳。"""
from collections import deque
import json
import os
import socket
import struct
import sys
import threading
import time

HEADER = struct.Struct("!II")
MAX_INFO = 65536
MAX_FRAME = 2 * 1024 * 1024


def read_packet(file):
    header = file.read(HEADER.size)
    if len(header) != HEADER.size:
        raise EOFError("画面连接已结束")
    n, size = HEADER.unpack(header)
    if not 0 < n <= MAX_INFO or size > MAX_FRAME:
        raise ValueError("画面大小不正确")
    data = file.read(n+size)
    if len(data) != n+size:
        raise EOFError("画面不完整")
    return header + data


class PairedCamera:
    """保存姿态线程最近实际取过的几帧 JPEG 引用，不重新编码。"""
    def __init__(self, camera):
        self.source = camera
        self.buffer = deque(maxlen=12)

    def __getattr__(self, name):
        return getattr(self.source, name)

    def latest_frame(self):
        stamp, frame = self.source.latest_frame()
        if frame and (not self.buffer or self.buffer[-1][0] != stamp):
            self.buffer.append((stamp, frame))
        return stamp, frame

    def pair(self, pose):
        timestamp = pose.get("time")
        if timestamp:
            for stamp, frame in reversed(tuple(self.buffer)):
                if stamp == timestamp:
                    return stamp, frame, pose
        # 首帧、推理超时或已淘汰的帧只能显示原图，不叠加上一帧骨架。
        stamp, frame = self.source.latest_frame()
        return stamp, frame or b"", {}


def pack(app, pose, jpeg):
    session = app.games.session
    game = session.state if session else {"active": False, "phase": "idle"}
    voice = app.display_voice
    # 会话号、云端授权等控制信息不进入画面通道。
    info = {"game": game, "pose": pose, "voice": voice, "control_error": app.robot.error,
            "problem": app.camera.error or app.games.vision.error,
            "cloud": max(0, int(app.expires_at-time.time()))}
    raw = json.dumps(info, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    return HEADER.pack(len(raw), len(jpeg)) + raw + jpeg


def stream(app, conn):
    conn.settimeout(4)
    last_stamp = None
    last_send = 0
    while not app.stopping.is_set() and conn.recv(1) == b"F":
        # 最多 24 帧/秒。客户端只预取少量帧，网络慢时直接取最新结果。
        while not app.stopping.is_set():
            now = time.monotonic()
            stamp, jpeg, pose = app.camera.pair(app.games.vision.latest())
            if now-last_send >= 1/24 and (stamp != last_stamp or now-last_send > .35):
                break
            app.stopping.wait(.005)
        if app.stopping.is_set():
            return
        conn.sendall(pack(app, pose, jpeg))
        last_stamp, last_send = stamp, time.monotonic()


def serve(app, folder):
    """单独线程处理网络背压，断线或慢客户端不会阻塞识别、运动和紧急停止。"""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(str(folder / "preview.sock"))
        listener.listen(2)
        listener.settimeout(.4)
        while not app.stopping.is_set():
            try:
                peer, _ = listener.accept()
            except socket.timeout:
                continue
            with peer:
                try:
                    stream(app, peer)
                except (OSError, TypeError, ValueError):
                    continue


def start(app, folder):
    threading.Thread(target=serve, args=(app, folder), daemon=True, name="xiaoxi-view").start()


def relay():
    # SSH 的标准输入只接收单字节取帧请求。此连接没有控制或写入设备的功能。
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        sock.connect(os.path.join(os.environ["XDG_RUNTIME_DIR"], "xiaoxi-robot", "preview.sock"))
        with sock.makefile("rb") as reader:
            while sys.stdin.buffer.read(1) == b"F":
                sock.sendall(b"F")
                sys.stdout.buffer.write(read_packet(reader))
                sys.stdout.buffer.flush()


if __name__ == "__main__":
    try:
        relay()
    except (OSError, ValueError, EOFError):
        pass
