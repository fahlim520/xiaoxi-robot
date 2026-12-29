# -*- coding: utf-8 -*-
"""
fah_camera.py —— 摄像头采集

对外只暴露 JPEG 字节流，不往外传 numpy 数组，方便在没装 OpenCV 的电脑上跑通页面。
真机（树莓派 + OpenCV）走 cv2.VideoCapture；
电脑上没有摄像头或没有 OpenCV 时，自动切到程序生成的假画面（MOCK）。
"""
import io
import http.client
import os
import time
import threading

import fah_config as cfg

try:
    import cv2
    HAS_CV2 = True
except Exception:
    cv2 = None
    HAS_CV2 = False

try:
    from PIL import Image, ImageDraw
    HAS_PIL = True
except Exception:
    HAS_PIL = False


def shrink_jpeg(jpeg_bytes, max_side):
    """把 JPEG 缩到最长边不超过 max_side；不需要缩就原样返回。"""
    if not jpeg_bytes:
        return jpeg_bytes
    try:
        if HAS_CV2:
            import numpy as np
            frame = cv2.imdecode(np.frombuffer(jpeg_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
            if frame is None:
                return jpeg_bytes
            h, w = frame.shape[:2]
            if max(h, w) <= max_side:
                return jpeg_bytes
            scale = float(max_side) / max(h, w)
            frame = cv2.resize(frame, (int(w * scale), int(h * scale)))
            ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
            return buf.tobytes() if ok else jpeg_bytes
        if HAS_PIL:
            img = Image.open(io.BytesIO(jpeg_bytes))
            if max(img.size) <= max_side:
                return jpeg_bytes
            img.thumbnail((max_side, max_side))
            out = io.BytesIO()
            img.convert("RGB").save(out, format="JPEG", quality=88)
            return out.getvalue()
    except Exception as exc:
        print("[camera] 缩放失败：%s" % exc)
    return jpeg_bytes


class CameraSource(object):
    def __init__(self, mock=None, robot=None):
        self.mock = cfg.MOCK_CAMERA if mock is None else bool(mock)
        self._jpeg = None
        self._frame_at = 0.0
        self._frame_size = (0, 0)
        self._lock = threading.Lock()
        self._stop = False
        self.cap = None
        self.error = ""
        self._tick = 0

        if robot is not None:
            self.mock = False
            self.error = "正在连接机器人摄像头"
        elif not self.mock:
            if not HAS_CV2:
                print("[camera] 没装 OpenCV，切到假画面 MOCK 模式")
                self.error = "缺少 OpenCV"
                self.mock = True
            else:
                self.error = "正在打开电脑摄像头"

        target = self._mock_loop if self.mock else self._camera_loop
        if robot is not None:
            self._thread = threading.Thread(target=self._robot_loop, args=(robot,), name="fah-camera")
        else:
            self._thread = threading.Thread(target=target, name="fah-camera")
        self._thread.daemon = True
        self._thread.start()

    # ------------------------------------------------------------
    def _robot_loop(self, robot):
        while not self._stop:
            try:
                with robot.opener.open(robot.camera_url, timeout=2) as response:
                    jpeg = response.read(4 * 1024 * 1024)
                if not (jpeg.startswith(b"\xff\xd8") and jpeg.endswith(b"\xff\xd9")):
                    raise ValueError("原厂摄像头未返回 JPEG")
                with self._lock:
                    self._jpeg = jpeg
                    self._frame_at = time.monotonic()
                self.error = ""
                time.sleep(0.12)
            except (OSError, ValueError, http.client.HTTPException):
                with self._lock:
                    self._jpeg = None
                self.error = "机器人摄像头没有画面，请检查原厂视频服务，或使用电脑摄像头"
                time.sleep(0.5)

    def _open(self):
        indices = [cfg.CAMERA_INDEX] if cfg.CAMERA_INDEX is not None else [0]
        # -1 表示自动，失败后再试 0/1/2
        if cfg.CAMERA_INDEX == -1:
            indices = [0, 1, 2] if os.name == "nt" else [-1, 0, 1, 2]
        for idx in indices:
            cap = None
            try:
                cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW if os.name == "nt" else cv2.CAP_ANY)
                if not cap.isOpened():
                    cap.release()
                    continue
                if os.name != "nt":
                    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc("Y", "U", "Y", "V"))
                cap.set(cv2.CAP_PROP_FPS, cfg.CAMERA_FPS)
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, cfg.CAMERA_WIDTH)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, cfg.CAMERA_HEIGHT)
                ok, _ = cap.read()
                if not ok:
                    cap.release()
                    continue
                if self._stop:
                    cap.release()
                    return False
                self.cap = cap
                print("[camera] 打开摄像头 index=%s" % idx)
                return True
            except Exception as exc:
                self.error = str(exc)
                if cap is not None:
                    cap.release()
        self.error = "未能打开电脑摄像头，请检查摄像头开关和设备占用。正在自动重连"
        return False

    def _camera_loop(self):
        unavailable_since = None
        while not self._stop:
            if self.cap is None:
                if not self._open():
                    time.sleep(2)
                    continue
                unavailable_since = None
            try:
                ok, frame = self.cap.read()
            except Exception as exc:
                self.error = str(exc)
                ok, frame = False, None

            # 有的 Windows 驱动在断开后仍每秒返回一张全零画面，read() 仍报成功。
            # 不向模型提交占位图，按持续时间而非失败帧数判断是否要重新打开。
            blank = ok and frame is not None and not frame.any()
            if not ok or frame is None or blank:
                now = time.monotonic()
                if unavailable_since is None:
                    unavailable_since = now
                elapsed = now - unavailable_since
                if blank or elapsed >= .5:
                    self.error = ("电脑摄像头返回纯黑画面，请检查隐私挡板和摄像头开关" if blank
                                  else "电脑摄像头暂时没有画面，正在自动重连")
                    with self._lock:
                        self._jpeg = None
                if elapsed >= 1.5:
                    try:
                        self.cap.release()
                    except Exception:
                        pass
                    self.cap = None
                    time.sleep(.5)
                else:
                    time.sleep(.05)
                continue

            unavailable_since = None
            if cfg.MIRROR:
                frame = cv2.flip(frame, 1)
            h, w = frame.shape[:2]
            if (w, h) != (cfg.CAMERA_WIDTH, cfg.CAMERA_HEIGHT):
                ratio = cfg.CAMERA_WIDTH / cfg.CAMERA_HEIGHT
                if w > h * ratio:
                    crop = int(h * ratio)
                    frame = frame[:, (w - crop) // 2:(w - crop) // 2 + crop]
                else:
                    crop = int(w / ratio)
                    frame = frame[(h - crop) // 2:(h - crop) // 2 + crop, :]
                frame = cv2.resize(frame, (cfg.CAMERA_WIDTH, cfg.CAMERA_HEIGHT))
            ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), cfg.JPEG_QUALITY])
            if ok:
                with self._lock:
                    self._jpeg = buf.tobytes()
                    self._frame_at = time.monotonic()
                    self._frame_size = (cfg.CAMERA_WIDTH, cfg.CAMERA_HEIGHT)
                self.error = ""
            # 摄像头的 read 已按设备帧率等待。
            time.sleep(0.001)

    def _mock_loop(self):
        """没有摄像头时生成一张会动的假画面，单纯为了能看见页面在工作。"""
        w, h = cfg.CAMERA_WIDTH, cfg.CAMERA_HEIGHT
        while not self._stop:
            self._tick += 1
            t = time.time()
            try:
                if HAS_PIL:
                    img = Image.new("RGB", (w, h), (28, 32, 38))
                    draw = ImageDraw.Draw(img)
                    for x in range(0, w, 2):
                        shade = int(40 + 30 * (x / float(w)))
                        draw.line([(x, 0), (x, h)], fill=(shade, shade + 6, shade + 14))
                    band = int((t * 90) % (w + 120)) - 60
                    draw.rectangle([band, 0, band + 60, h], fill=(70, 110, 180))
                    draw.text((12, 12), "FAH MOCK CAMERA", fill=(240, 240, 240))
                    draw.text((12, 32), time.strftime("%Y-%m-%d %H:%M:%S"), fill=(200, 200, 200))
                    draw.text((12, h - 24), "no camera / opencv - demo only", fill=(180, 180, 180))
                    out = io.BytesIO()
                    img.save(out, format="JPEG", quality=cfg.JPEG_QUALITY)
                    data = out.getvalue()
                else:
                    data = None
                if data:
                    with self._lock:
                        self._jpeg = data
                        self._frame_at = time.monotonic()
                        self._frame_size = (w, h)
            except Exception as exc:
                print("[camera][MOCK] 出图失败：%s" % exc)
            time.sleep(1.0 / 10)

    # ------------------------------------------------------------
    def latest_jpeg(self):
        return self.latest_frame()[1]

    def latest_frame(self):
        with self._lock:
            if time.monotonic() - self._frame_at > 0.8:
                return self._frame_at, None
            return self._frame_at, self._jpeg

    def wait_ready(self, timeout=5.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.latest_jpeg():
                return True
            time.sleep(0.05)
        return False

    def save_snapshot(self):
        """把当前帧存到 captures/ 下，返回 (jpeg, 相对路径)。"""
        jpeg = self.latest_jpeg()
        if not jpeg:
            raise RuntimeError(self.error or "摄像头还没有画面")
        if not os.path.isdir(cfg.CAPTURE_DIR):
            os.makedirs(cfg.CAPTURE_DIR)
        name = "fah_%s.jpg" % time.strftime("%Y%m%d_%H%M%S")
        # 同一秒点两次也不覆盖
        path = os.path.join(cfg.CAPTURE_DIR, name)
        seq = 1
        while os.path.exists(path):
            name = "fah_%s_%d.jpg" % (time.strftime("%Y%m%d_%H%M%S"), seq)
            path = os.path.join(cfg.CAPTURE_DIR, name)
            seq += 1
        with open(path, "wb") as f:
            f.write(jpeg)
        return jpeg, "/captures/" + name

    def close(self):
        self._stop = True
        self._thread.join(timeout=2.5)
        if self.cap is not None and not self._thread.is_alive():
            try:
                self.cap.release()
            except Exception:
                pass
            self.cap = None
