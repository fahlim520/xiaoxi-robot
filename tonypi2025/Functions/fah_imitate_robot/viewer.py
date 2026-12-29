"""在 Windows 本机展示小熙的实时画面。只读、按需取帧，不采集电脑音视频。"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import socket
import threading
import time
import urllib.request
import webbrowser

from launch import HERE, SOURCE, RobotOutput, settings
from preview import read_packet

HOST = "127.0.0.1"
PORT = 8092
APP_ID = b"xiaoxi-onboard-view-1"
REMOTE = 'exec /usr/bin/python3 -B -u "$XDG_RUNTIME_DIR/xiaoxi-robot/preview.py"'
WEB = SOURCE / "web"


def assets():
    # 沿用两款游戏的 HTML、CSS 和渲染逻辑，单独加载观察页的数据源。
    page = (WEB / "play.html").read_text("utf8")
    page = page.replace('<html lang="zh-CN">', '<html lang="zh-CN" data-onboard-view>')
    page = page.replace('<script src="/voice.js" defer></script>', '<link rel="stylesheet" href="/viewer.css">')
    page = page.replace('</head>', '<script src="/viewer.js" defer></script>\n</head>')
    page = page.replace('<img id="live" alt="" hidden>',
                        '<canvas id="live" width="640" height="480" aria-label="小熙摄像头实时画面" hidden></canvas>')
    if ('data-onboard-view' not in page or '<canvas id="live"' not in page
            or '/viewer.css' not in page or '/viewer.js' not in page or '/voice.js' in page):
        raise RuntimeError("游戏页面缺少预览组件")
    files = {"/": ("text/html", page.encode()), "/api/viewer": ("text/plain", APP_ID),
             "/favicon.ico": ("image/x-icon", (WEB / "xiaoxi.ico").read_bytes())}
    for file in (WEB/"play.css", WEB/"play.js", HERE/"viewer.js", HERE/"viewer.css"):
        kind = "text/css" if file.suffix == ".css" else "application/javascript"
        files["/"+file.name] = kind, file.read_bytes()
    return files


class Frames:
    """所有标签共用一个 SSH 连接。只留最新一包，离开前台后自动断开。"""
    def __init__(self, host):
        self.host = host
        self.condition = threading.Condition()
        self.sequence = 0
        self.data = None
        self.error = "正在连接小熙摄像头…"
        self.until = 0
        self.closed = False
        self.thread = threading.Thread(target=self.run, name="xiaoxi-camera-stream", daemon=True)
        self.thread.start()

    def latest(self, previous):
        with self.condition:
            self.until = time.monotonic() + 2
            self.condition.notify_all()
            self.condition.wait_for(lambda: self.closed or self.sequence != previous, timeout=1.1)
            if self.sequence == previous:
                return previous, None, self.error or "正在等待新画面…"
            return self.sequence, self.data, self.error

    def publish(self, packet=None, error=""):
        with self.condition:
            self.sequence += 1
            self.data, self.error = packet, error
            self.condition.notify_all()

    def run(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.closed or time.monotonic() < self.until)
                if self.closed:
                    return
            link = RobotOutput(self.host)
            try:
                ssh = link.connect()
                with ssh.get_transport().open_session(timeout=5) as ch:
                    ch.settimeout(4)
                    ch.exec_command(REMOTE)
                    # 允许预取一帧，限制慢网络下的排队长度。
                    ch.sendall(b"FF")
                    with ch.makefile("rb") as stream:
                        while not self.closed and time.monotonic() < self.until:
                            self.publish(read_packet(stream))
                            ch.sendall(b"F")
                self.publish(None, "正在恢复画面…")
            except Exception as exc:
                if isinstance(exc, (EOFError, BrokenPipeError)):
                    problem = "机身版未提供画面，请启动「小熙机身版」。"
                else:
                    problem = "暂时连不上小熙，正在重连。请检查机器人电源和网络。"
                self.publish(None, problem)
                with self.condition:
                    self.condition.wait_for(lambda: self.closed, timeout=1.5)
            finally:
                link.close()

    def close(self):
        with self.condition:
            self.closed = True
            self.data = None
            self.condition.notify_all()
        self.thread.join(1)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_message(self, *_):
        pass

    def reply(self, code, typ, payload, seq=None):
        self.send_response(code)
        text = typ.startswith("text/") or typ == "application/javascript"
        self.send_header("Content-Type", typ + ("; charset=utf-8" if text else ""))
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=()")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        if seq is not None:
            self.send_header("X-Frame-Number", str(seq))
        try:
            self.end_headers()
            self.wfile.write(payload)
        except OSError:
            self.close_connection = True

    def do_GET(self):
        port = self.server.server_port
        if self.headers.get("Host") not in (f"{HOST}:{port}", f"localhost:{port}"):
            return self.reply(403, "text/plain", b"local only")
        path = self.path.split("?")[0]
        if path in self.server.assets:
            return self.reply(200, *self.server.assets[path])
        if path != "/frame":
            return self.reply(404, "text/plain", b"not found")
        if self.headers.get("X-Xiaoxi-View") != "1" or self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
            return self.reply(403, "text/plain", b"local viewer only")
        try:
            old = int(self.headers.get("X-Frame-Number", "0"))
        except ValueError:
            return self.reply(400, "text/plain", b"invalid frame number")
        seq, data, error = self.server.frames.latest(old)
        if data is None:
            return self.reply(503, "text/plain", error.encode(), seq)
        return self.reply(200, "application/octet-stream", data, seq)

    def do_POST(self):
        self.close_connection = True
        return self.reply(405, "text/plain", b"read only")


class LocalViewer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--open-browser", action="store_true")
    args = parser.parse_args()
    address = f"http://{HOST}:{PORT}/"
    try:
        server = LocalViewer((HOST, PORT), Handler)
    except OSError:
        http = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with http.open(address+"api/viewer", timeout=2) as reply:
            if reply.read(128) != APP_ID:
                raise RuntimeError("8092 已被其他程序占用")
        if args.open_browser:
            webbrowser.open(address)
        return
    with server:
        server.assets = assets()
        server.frames = Frames(settings()[0])
        print("小熙实时画面", address, "（关闭此窗口只结束预览）", flush=True)
        try:
            if args.open_browser:
                webbrowser.open(address)
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.frames.close()


if __name__ == "__main__":
    main()
