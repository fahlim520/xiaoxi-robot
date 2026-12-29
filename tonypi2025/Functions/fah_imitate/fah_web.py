# -*- coding: utf-8 -*-
"""
fah_web.py —— 页面 + 视频流 + 接口

接口：
  GET  /                 页面
  GET  /stream.mjpg      实时画面（MJPEG）
  GET  /captures/xxx.jpg 看这次截到的原图
  GET  /api/health       状态（模型名、是否 mock）
  POST /api/imitate      截图 → 问模型 → 动舵机
  POST /api/stand        回站立位
"""
import json
import os
import socket
import time
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import fah_config as cfg
import fah_qwen as qwen
from fah_camera import CameraSource, shrink_jpeg
from fah_servo import ServoDriver
from fah_game import Games

WEB_DIR = os.path.join(cfg.BASE_DIR, "web")
STATIC_TYPES = {
    "/control": ("index.html", "text/html; charset=utf-8"),
    "/play.js": ("play.js", "application/javascript; charset=utf-8"),
    "/voice.js": ("voice.js", "application/javascript; charset=utf-8"),
    "/speech.mp3": ("boy.mp3", "audio/mpeg"),
    "/speech.json": ("boy.json", "application/json; charset=utf-8"),
    "/play.css": ("play.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}


class FahApp(object):
    def __init__(self, mock_camera=None, mock_qwen=None, mock_servo=None, robot=None, pc_camera=False):
        self.mock_qwen = False if robot else cfg.MOCK_QWEN if mock_qwen is None else bool(mock_qwen)
        self.robot = robot
        self.camera = CameraSource(False if robot else mock_camera, robot=None if pc_camera else robot)
        self.pc_camera = pc_camera or robot is None
        self.servo = ServoDriver(mock_servo, robot=robot)
        self.busy = threading.Lock()
        self.last_result = None
        self.pose_token = 0
        self.started_at = time.time()
        self.games = Games(self)
        self.voice = None

    # ------------------------------------------------------------
    def health(self):
        robot_error = self.robot.error if self.robot else ""
        if self.robot and not self.busy.locked():
            robot_error = self.robot.status()
        return {
            "ok": True,
            "model": "MOCK" if self.mock_qwen else cfg.QWEN_MODEL,
            "mock_camera": self.camera.mock,
            "mock_servo": self.servo.mock,
            "servo_error": robot_error or self.servo.last_error,
            "robot_address": self.robot.address if self.robot else None,
            "camera_error": self.camera.error,
            "pc_camera": self.pc_camera,
            "mirrored": cfg.MIRROR,
            "game_version": 1,
            "voice_test": bool(self.voice and self.voice.test),
            "model_configured": self.mock_qwen or bool(cfg.QWEN_API_KEY),
            "legs_enabled": cfg.LEGS_ENABLED,
            "head_mode": cfg.HEAD_MODE,
            "capture_delay_ms": cfg.CAPTURE_DELAY_MS,
            "presets": [{"name": p["name"], "label": p["label"]} for p in cfg.PRESETS
                        if p["name"] != "head_down" or cfg.HEAD_MODE == "pwm"
                        or (cfg.HEAD_MODE == "bus" and self.robot is None)],
            "uptime": round(time.time() - self.started_at, 1),
            "last": self.last_result,
        }

    def _apply_pose(self, targets, head_only=False):
        safe = self.servo.apply(targets, head_only=head_only)
        if not self.servo.mock:
            time.sleep(cfg.MOVE_TIME_MS / 1000.0)
        self.pose_token += 1
        self._schedule_auto_stand(self.pose_token, head_only=head_only)
        return safe

    def preset(self, name):
        """执行一个预设姿势（不调用模型），用来直接看肢体动作到不到位。"""
        item = None
        for p in cfg.PRESETS:
            if p["name"] == name:
                item = p
                break
        if item is None:
            return 404, {"ok": False, "error": "没有这个预设动作"}
        if item.get("frames") and not cfg.LEGS_ENABLED:
            return 409, {"ok": False, "error": "腿部动作已锁定"}
        if name == "head_down" and (cfg.HEAD_MODE == "none" or
                                   (self.robot and cfg.HEAD_MODE != "pwm")):
            return 409, {"ok": False, "error": "网页头部控制已暂停"}

        if not self.busy.acquire(False):
            return 409, {"ok": False, "error": "上一个动作还没做完，等两秒再点"}

        started = time.time()
        try:
            degrees = item.get("degrees")
            if name == "stand":
                self.servo.stand()
                self.pose_token += 1
            elif item.get("action"):
                self.servo.play_action(item["action"], item.get("frames"))
                self.pose_token += 1
                self._schedule_auto_stand(self.pose_token)
            else:
                self._apply_pose(self.servo.pulses_from_degrees(degrees),
                                 head_only=name == "head_down")
            safe = dict(self.servo.current)

            payload = {
                "ok": True,
                "action_name": item["label"],
                "description": "预设动作，以下为结束时的舵机目标",
                "degrees": degrees,
                "joints": self.servo.describe(safe, degrees),
                "targets": safe,
                "preset": name,
                "mock_servo": self.servo.mock,
                "elapsed": round(time.time() - started, 2),
            }
            print("[app] 预设 %s | %s | %.2fs" % (name, item["label"], payload["elapsed"]))
            return 200, payload
        except Exception as exc:
            print("[app] 预设执行失败：%s" % exc)
            return 500, {"ok": False, "error": str(exc)}
        finally:
            self.busy.release()

    def imitate(self):
        if not self.busy.acquire(False):
            return 409, {"ok": False, "error": "上一个动作还没做完，等两秒再点"}

        started = time.time()
        snapshot_url = None
        try:
            if self.camera.mock and not self.mock_qwen:
                raise RuntimeError("当前是模拟画面，请连接真实摄像头后再模仿")
            # 先等一会儿再截，给人留出摆好动作的时间
            delay = cfg.CAPTURE_DELAY_MS / 1000.0
            if delay > 0:
                time.sleep(delay)

            jpeg, snapshot_url = self.camera.save_snapshot()
            send_jpeg = shrink_jpeg(jpeg, cfg.QWEN_MAX_SIDE)

            result = qwen.analyze(send_jpeg, mock=self.mock_qwen)

            degrees = result.get("degrees")
            if degrees is not None:
                targets = self.servo.pulses_from_degrees(degrees)
            else:
                targets = result["targets"]

            safe = self._apply_pose(targets)

            payload = {
                "ok": True,
                "action_name": result["action_name"],
                "description": result["description"],
                "confidence": result.get("confidence", 0.0),
                "snapshot": snapshot_url,
                "joints": self.servo.describe(safe, degrees),
                "degrees": degrees,
                "targets": safe,
                "delay_ms": cfg.CAPTURE_DELAY_MS,
                "mock": bool(result.get("mock", False)),
                "mock_servo": self.servo.mock,
                "model": "MOCK" if self.mock_qwen else cfg.QWEN_MODEL,
                "elapsed": round(time.time() - started, 2),
                "raw": result.get("raw", ""),
            }
            self.last_result = payload
            print("[app] %s | %s | %.2fs" % (payload["action_name"], payload["description"], payload["elapsed"]))
            return 200, payload

        except qwen.FahModelError as exc:
            print("[app] 模型出错：%s" % exc)
            return 502, {"ok": False, "error": str(exc), "snapshot": snapshot_url,
                         "elapsed": round(time.time() - started, 2)}
        except Exception as exc:
            print("[app] 出错：%s" % exc)
            return 500, {"ok": False, "error": "出错了：%s" % exc, "snapshot": snapshot_url}
        finally:
            self.busy.release()

    def stand(self):
        if not self.busy.acquire(False):
            return 409, {"ok": False, "error": "正在执行动作，稍后再试"}
        try:
            info = self.servo.stand() or {}
            self.pose_token += 1
            return 200, {"ok": True,
                         "mock_servo": self.servo.mock,
                         "arms_verified": info.get("arms_verified", False),
                         "checked_arms": info.get("checked_arms", 0),
                         "changed": bool(info.get("changed", True)),
                         "max_dev": int(info.get("max_dev", 0)),
                         "frames": int(info.get("frames", 0))}
        except Exception as exc:
            return 500, {"ok": False, "error": str(exc)}
        finally:
            self.busy.release()

    def _schedule_auto_stand(self, token, head_only=False):
        if not cfg.AUTO_STAND_MS:
            return

        def worker():
            time.sleep(cfg.AUTO_STAND_MS / 1000.0)
            with self.busy:
                if token != self.pose_token:
                    return
                try:
                    body_at_rest = all(self.servo.current[sid] == neutral
                                       for sid, neutral in cfg.STAND_POSE.items() if sid < 17)
                    if head_only and body_at_rest:
                        self.servo.apply(cfg.STAND_POSE, head_only=True)
                    else:
                        self.servo.stand()
                    print("[app] 保持结束，回站立位")
                except Exception as exc:
                    print("[app] 自动回位失败：%s" % exc)

        th = threading.Thread(target=worker, name="fah-autostand")
        th.daemon = True
        th.start()


class Handler(BaseHTTPRequestHandler):
    server_version = "fah-imitate/1.0"
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    # 默认每来一个请求就打一行日志，太吵，关掉
    def log_message(self, fmt, *args):
        pass

    def handle(self):
        # Windows 浏览器关闭长连接时可能重置套接字。会话另有心跳超时保护。
        try:
            super().handle()
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            self.close_connection = True

    @property
    def app(self):
        return self.server.app

    # ------------------------------------------------------------
    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path

        if path == "/api/local" and self.client_address[0] == "127.0.0.1":
            return self._send_json(200, {
                "ok": True, "app": "fah-imitate", "robot": self.app.robot.address if self.app.robot else None,
                "pc_camera": self.app.pc_camera, "mock": self.app.servo.simulate,
                "voice_test": bool(self.app.voice and self.app.voice.test),
                "mic_ready": bool(self.app.voice and self.app.voice.mic.ready),
            })
        if path in ("/", "/index.html"):
            return self._send_static("play.html", "text/html; charset=utf-8")
        if path == "/api/game/state":
            return self._send_json(200, self.app.games.poll(None))
        if path in STATIC_TYPES:
            name, ctype = STATIC_TYPES[path]
            return self._send_static(name, ctype)
        if path == "/stream.mjpg":
            return self._stream()
        if path == "/snapshot.jpg":
            return self._snapshot()
        if path == "/api/health":
            return self._send_json(200, self.app.health())
        if path.startswith("/captures/"):
            return self._send_capture(path)
        return self._send_json(404, {"ok": False, "error": "没有这个地址"})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        origin = self.headers.get("Origin", "")
        if origin and origin != "http://" + self.headers.get("Host", ""):
            self.close_connection = True
            return self._send_json(403, {"error": "请从本机控制页面操作"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 <= length <= 4096:
                raise ValueError
            raw = self.rfile.read(length)
            if path == "/api/local/stop" and self.client_address[0] == "127.0.0.1":
                command = self.headers.get("X-Fah-Local")
                if command != "stop" and not (command == "stop-trial" and self.app.voice and self.app.voice.test):
                    return self._send_json(403, {"error": "请从相应的本机页面退出"})
                self.app.games.stop()
                self.close_connection = True
                self._send_json(200, {"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            if path.startswith("/api/game/"):
                options = json.loads(raw or b"{}")
                if not isinstance(options, dict):
                    raise ValueError
                voice = getattr(self.app, "voice", None)
                local = self.client_address[0] == "127.0.0.1"
                if path == "/api/game/leave" and local:
                    if voice:
                        voice.release(options.get("tab"))
                    if options.get("id"):
                        self.app.games.stop(options["id"])
                    return self._send_json(200, {"ok": True})
                if path == "/api/game/start":
                    if voice and voice.test:
                        return self._send_json(409, {"error": "本机语音试玩只接受对话"})
                    return self._send_json(*self.app.games.start(options))
                if path == "/api/game/poll":
                    speech = None
                    if voice and local and self.headers.get("X-Fah-Voice") == "1":
                        speech = voice.poll(options)
                    if voice and voice.test:
                        result = dict(ok=True, game=dict(active=False, phase="idle"), pose={}, problem="")
                    else:
                        result = self.app.games.poll(options.get("id"), options.get("preview"))
                    return self._send_json(200, dict(result, voice=speech))
                if path == "/api/game/stop":
                    if voice and local:
                        voice.release(options.get("tab"))
                    return self._send_json(200, self.app.games.stop(options.get("id")))
        except (ValueError, UnicodeError):
            self.close_connection = True
            return self._send_json(400, {"error": "参数格式不正确"})

        if path == "/api/imitate":
            code, body = self.app.imitate()
            return self._send_json(code, body)
        if path == "/api/stand":
            code, body = self.app.stand()
            return self._send_json(code, body)
        if path == "/api/preset":
            qs = urllib.parse.parse_qs(parsed.query)
            name = (qs.get("name") or [""])[0]
            code, body = self.app.preset(name)
            return self._send_json(code, body)
        return self._send_json(404, {"ok": False, "error": "没有这个接口"})

    # ------------------------------------------------------------
    def _send_json(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_static(self, name, ctype):
        path = os.path.join(WEB_DIR, name)
        if not os.path.isfile(path):
            return self._send_json(404, {"ok": False, "error": "缺少文件：%s" % name})
        with open(path, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_capture(self, path):
        name = os.path.basename(path)
        full = os.path.join(cfg.CAPTURE_DIR, name)
        if not name or not os.path.isfile(full):
            return self._send_json(404, {"ok": False, "error": "没有这张图"})
        with open(full, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _snapshot(self):
        """单帧 JPEG，给前端在 MJPEG 不通时轮询用。"""
        jpeg = self.app.camera.latest_jpeg()
        if not jpeg:
            return self._send_json(503, {"ok": False, "error": "摄像头还没有画面"})
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(jpeg)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(jpeg)

    def _stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=fahframe")
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()

        interval = 1.0 / 22.0
        previous = 0
        try:
            while True:
                stamp, jpeg = self.app.camera.latest_frame()
                if not jpeg:
                    break
                if stamp != previous:
                    previous = stamp
                    self.wfile.write(b"--fahframe\r\n")
                    self.wfile.write(("Content-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(jpeg)).encode("ascii"))
                    self.wfile.write(jpeg)
                    self.wfile.write(b"\r\n")
                time.sleep(interval)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass


class FahServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, addr, app):
        self.app = app
        ThreadingHTTPServer.__init__(self, addr, Handler)


def guess_ip():
    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def serve(app, host=None, port=None, open_browser=False):
    host = host or cfg.HOST
    port = port or cfg.PORT
    httpd = FahServer((host, port), app)
    browser_host = "127.0.0.1" if host == "0.0.0.0" else host
    print("")
    print("  小熙 · 动作乐园已启动")
    print("  电脑浏览器打开 http://%s:%d/  （按 Ctrl+C 停止）" % (browser_host, port))
    if host == "0.0.0.0":
        print("  局域网地址 http://%s:%d/" % (guess_ip(), port))
    print("")
    if open_browser:
        url = "http://%s:%d/" % (browser_host, port)
        threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止…")
    finally:
        httpd.server_close()
        if app.voice:
            app.voice.close()
        app.games.close()
        app.camera.close()
        with app.busy:
            app.pose_token += 1
            app.servo.close()
