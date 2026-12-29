# -*- coding: utf-8 -*-
"""在电脑上识别单人姿态。推理用原始方向，显示坐标始终按照镜子处理。"""
import math
from contextlib import ExitStack
from pathlib import Path
import threading
import time
from typing import NamedTuple, Optional

import fah_config as cfg

MODEL_DIR = Path(__file__).resolve().parent.parent / "model"
MODEL = MODEL_DIR / "pose_landmarker_full.task"
if not MODEL.is_file():
    MODEL = MODEL_DIR / "pose_landmarker_lite.task"
MAX_FRAME_AGE = 0.45
FACE_MODEL = MODEL_DIR / "face_landmarker.task"


class Body(NamedTuple):
    """朝自己右方转肩为正弧度。长度都取自图像，不能用米制骨长估计远近。"""
    yaw: float
    torso: Optional[float]
    feet: Optional[float]
    knees: Optional[float]
    span: Optional[float] = None
    hips: Optional[float] = None
    head_width: Optional[float] = None


def body_features(landmarks, points, xyz, aspect):
    left, right = landmarks[11:13]
    span = (left.x-right.x)*aspect
    # 只量肩线相对相机的转角。转肩时收窄的投影不能直接算成后退。
    yaw = math.atan2(xyz[12][2]-xyz[11][2], xyz[11][0]-xyz[12][0])
    image_yaw = math.atan2(right.z-left.z, left.x-right.x)
    if abs(yaw) > 1.55:
        yaw = image_yaw
    else:
        yaw = .7*yaw + .3*image_yaw
    torso = feet = knees = hips = head_width = None
    if points[23] and points[24]:
        height = (landmarks[23].y+landmarks[24].y-left.y-right.y)/2
        hip_width = (landmarks[23].x-landmarks[24].x)*aspect
        if height > .09:
            torso = height
            if hip_width > .05:
                hips = hip_width
            if points[25] and points[26]:
                knees = abs(landmarks[25].y-landmarks[26].y)/height
    if points[27] and points[28]:
        feet = max(landmarks[27].y, landmarks[28].y)
    if points[7] and points[8]:
        width = (landmarks[7].x-landmarks[8].x)*aspect
        if width > .035:
            head_width = width
    return Body(yaw, torso, feet, knees, span, hips, head_width)


def face_angles(matrix):
    """正脸的法向量是旋转矩阵的第三列。向自己右侧看、低头为正。"""
    x, y, z = (float(matrix[i][2]) for i in range(3))
    if not all(math.isfinite(n) for n in (x, y, z)) or z <= 0.25:
        return None
    return [math.atan2(-x, z), math.atan2(-y, math.hypot(x, z))]


def detect_face(detector, rgb, marks, mp, np):
    """用身体关键点定位脸部裁剪框，再单独估计朝向。侧脸不要求两只耳朵都可见。"""
    h, w = rgb.shape[:2]
    # 用成对的眼睛和鼻尖定位。转头时单侧耳朵消失不会把裁剪框拉偏。
    anchors = [marks[i] for i in (0, 2, 5) if visible(marks[i])]
    if len(anchors) < 2:
        anchors.extend(marks[i] for i in (7, 8) if visible(marks[i]))
    if len(anchors) < 2:
        return None
    x = round(w*sum(p.x for p in anchors)/len(anchors))
    y = round(h*sum(p.y for p in anchors)/len(anchors))
    radius = int(max(48, abs(marks[11].x-marks[12].x)*w*.68))
    x0, y0 = max(0, x-radius), max(0, y-radius)
    crop = np.ascontiguousarray(rgb[y0:y+radius, x0:x+radius])
    if min(crop.shape[:2]) < 45:
        return None
    result = detector.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=crop))
    if len(result.facial_transformation_matrixes) != 1 or not result.face_landmarks:
        return None
    nose = result.face_landmarks[0][1]
    if math.hypot(x0+nose.x*crop.shape[1]-x, y0+nose.y*crop.shape[0]-y) > radius*.6:
        return None
    return face_angles(result.facial_transformation_matrixes[0])


def clamp(value, low, high):
    return min(high, max(low, value))


def visible(point):
    return (point.visibility >= 0.55 and point.presence >= 0.5
            and 0 <= point.x <= 1 and 0 <= point.y <= 1
            and math.isfinite(point.z))


def _dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def _unit(v):
    length = math.hypot(*v)
    return tuple(x/length for x in v) if length > 1e-5 else None


def _delta(a, b):
    return tuple(x-y for x, y in zip(a, b))


def _cross(a, b):
    x, y, z = a
    u, v, w = b
    return y*w-z*v, z*u-x*w, x*v-y*u


def _ramp(value, low, high):
    return clamp((value-low)/(high-low), 0, 1)


def _body_axes(points):
    # MediaPipe 的 z 向镜头外增大。按肩线去除身体转向和轻微歪斜的影响。
    side = _unit(_delta(points[11], points[12]))
    if not side or side[0] < 0.45:
        return None
    front = _unit(_cross((0, 1, 0), side))
    down = _cross(side, front)
    return side, down, front


def _arm_angles(points, axes, i, upper_screen, lower_screen):
    """将三维上臂分到侧举、前摆两轴，肘角独立由上臂和前臂相对方向确定。"""
    upper = _unit(_delta(points[i+2], points[i]))
    lower = _unit(_delta(points[i+4], points[i+2]))
    if not upper or not lower:
        return None
    sign = 1 if i == 11 else -1
    side, down, front = axes
    x = sign * _dot(upper, side)
    y = _dot(upper, down)
    z = _dot(upper, front)
    fore_z = _dot(lower, front)
    elevation = math.degrees(math.acos(clamp(y, -1, 1)))

    # 接近纯侧举时，不把模型的少量深度误差映射到走路摆臂轴。
    # 正上方深度方向不可靠，优先沿侧举轴上举，避免两个肩轴突然对调。
    outward = max(0, x)
    depth = max(0, abs(z) - (0.12 if z >= 0 else 0.19))
    dominance = depth / max(0.01, outward + depth)
    weight = _ramp(dominance, 0.28, 0.76)
    if y < 0:
        weight *= _ramp(abs(z), 0.12, 0.42)
    if x < -0.18 and z < 0.25:
        elevation *= _ramp(x, -0.52, -0.18)
    # 斜向允许同时转动两轴，限制组合行程，避免一次拉满两个肩关节。
    spread = elevation * (1-weight)
    swing = elevation * weight
    if z < 0:
        swing = -min(swing, 28)

    # 不能从二维夹角判断伸向镜头的手臂是否弯曲。直臂在图像里可能折回，
    # 或肩、肘、腕重叠。此时保持肘近伸直，给肩前摆优先权。
    bend = math.degrees(math.acos(clamp(_dot(upper, lower), -1, 1)))
    short = max(upper_screen, lower_screen) < 0.38
    reaching = z > 0.52 and (fore_z > 0.46 or short or lower_screen < 0.28)
    if reaching or (fore_z > 0.68 and lower_screen < 0.36):
        bend = 0
    elif min(upper_screen, lower_screen) < 0.18 and abs(z) > 0.44:
        bend *= _ramp(lower_screen, 0.20, 0.60)
    elif x > 0.42 and x*_dot(lower, down) - y*sign*_dot(lower, side) < -0.16:
        # 侧平举之后向上弯肘，与垂臂时向身体内收方向相反。
        bend = -bend
    return round(spread, 1), round(clamp(bend, -100, 110), 1), round(swing, 1)


def extract(landmarks, aspect, world=None):
    """左右顺序取孩子自身的左右。只在相关关节可见时输出可执行特征。"""
    points = [[round(1 - p.x, 4), round(p.y, 4)] if visible(p) else None
              for p in landmarks]
    pose = {"points": points, "arms": None, "face": None, "body": None, "swing": [0, 0]}
    if not all(points[i] for i in (11, 12)):
        return pose
    left, right = landmarks[11:13]
    shoulder_width = abs(left.x - right.x) * aspect
    if shoulder_width < 0.065 or left.x <= right.x:
        return pose
    # 首选米制世界坐标。降级时把归一化 x、z 统一到与 y 相同的单位。
    xyz = [(p.x, p.y, p.z) for p in world] if world else []
    if len(xyz) < 17 or not all(math.isfinite(n) for p in xyz[11:17] for n in p):
        xyz = [(p.x*aspect, p.y, p.z*aspect) for p in landmarks]
    axes = _body_axes(xyz)
    # 镜子按左右两侧独立跟随，评分仍要求两侧同时可见。
    parts = [None, None]
    for side, i in enumerate((11, 12)):
        if not axes or not points[i + 2] or not points[i + 4]:
            continue
        shoulder, elbow, wrist = landmarks[i], landmarks[i + 2], landmarks[i + 4]
        upper = ((elbow.x - shoulder.x) * aspect, elbow.y - shoulder.y)
        lower = ((wrist.x - elbow.x) * aspect, wrist.y - elbow.y)
        angles = _arm_angles(xyz, axes, i, math.hypot(*upper)/shoulder_width,
                             math.hypot(*lower)/shoulder_width)
        if angles:
            spread, bend, swing = angles
            parts[side] = [spread, bend]
            pose["swing"][side] = swing
    if all(parts):
        pose["arms"] = parts[0] + parts[1]
        pose["wrist_heights"] = [round((landmarks[i].y - landmarks[i+4].y) / shoulder_width, 3)
                                 for i in (11, 12)]
    else:
        pose["arm_parts"] = parts
    if all(points[i] for i in (0, 2, 5, 7, 8)):
        nose, ear_l, ear_r = landmarks[0], landmarks[7], landmarks[8]
        dx, dy = (ear_l.x - ear_r.x) * aspect, ear_l.y - ear_r.y
        width = math.hypot(dx, dy)
        if dx > 0.04 and width > shoulder_width*0.18 and abs(dy) < 0.58*dx:
            # 按耳线旋正，避免歪头、转头导致投影耳距变短时俯仰值突变。
            nx = (nose.x - (ear_l.x + ear_r.x) * 0.5) * aspect
            ny = nose.y - (ear_l.y + ear_r.y) * 0.5
            scale = width * max(width, 0.33 * shoulder_width)
            yaw = -(nx*dx + ny*dy) / scale
            pitch = (ny*dx - nx*dy) / scale
            pose["face"] = [round(yaw, 3), round(pitch, 3)]
    pose["body"] = body_features(landmarks, points, xyz, aspect)
    return pose


class PoseStream:
    """仅当游戏页正在观看时推理，始终读取最新帧。"""
    def __init__(self, camera):
        self.camera = camera
        self.frame = {}
        self.error = ""
        self.last_view = 0
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = None
        self.track_head = False

    def watch(self):
        self.last_view = time.monotonic()
        with self.lock:
            if self.thread is None:
                self.thread = threading.Thread(target=self._run, name="fah-pose", daemon=True)
                self.thread.start()

    def latest(self):
        frame = self.frame
        if time.monotonic() - frame.get("time", 0) > MAX_FRAME_AGE:
            return {}
        return frame

    def _run(self):
        try:
            import cv2
            import numpy as np
            import mediapipe as mp
            from mediapipe.tasks.python import vision

            options = vision.PoseLandmarkerOptions(
                base_options=mp.tasks.BaseOptions(model_asset_buffer=MODEL.read_bytes()),
                running_mode=vision.RunningMode.VIDEO, num_poses=2,
                min_pose_detection_confidence=0.55,
                min_pose_presence_confidence=0.55,
                min_tracking_confidence=0.55,
            )
            last_stamp = -1
            last_count = time.monotonic()
            count = fps = 0
            with ExitStack() as stack:
                detector = stack.enter_context(vision.PoseLandmarker.create_from_options(options))
                face_detector = None
                if FACE_MODEL.is_file():
                    try:
                        face_options = vision.FaceLandmarkerOptions(
                            base_options=mp.tasks.BaseOptions(model_asset_buffer=FACE_MODEL.read_bytes()),
                            running_mode=vision.RunningMode.IMAGE, num_faces=1,
                            min_face_detection_confidence=.45, min_face_presence_confidence=.5,
                            output_facial_transformation_matrixes=True)
                        face_detector = stack.enter_context(
                            vision.FaceLandmarker.create_from_options(face_options))
                    except (ValueError, RuntimeError, OSError) as exc:
                        print("[face] 无法加载人脸模型，改用身体关键点", exc)
                while not self.stop.is_set():
                    if time.monotonic() - self.last_view > 2:
                        self.stop.wait(0.15)
                        continue
                    stamp, jpeg = self.camera.latest_frame()
                    ms = int(stamp * 1000)
                    if not jpeg or ms <= last_stamp:
                        self.stop.wait(0.007)
                        continue
                    last_stamp = ms
                    image = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
                    if image is None:
                        continue
                    if cfg.MIRROR:
                        image = cv2.flip(image, 1)
                    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
                    sample = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                    result = detector.detect_for_video(sample, ms)
                    people = result.pose_landmarks
                    world = result.pose_world_landmarks
                    pose = extract(people[0], rgb.shape[1] / rgb.shape[0],
                                   world[0] if world else None) if len(people) == 1 else {}
                    if self.track_head and pose.get("body") and face_detector is not None:
                        # 同一局中始终使用同一种角度，短暂丢脸时保持，不混用耳距比值。
                        try:
                            pose["face"] = detect_face(face_detector, rgb, people[0], mp, np)
                        except (ValueError, RuntimeError, IndexError):
                            # 单帧裁剪或人脸推理失败时只暂停头部，手臂和转肩照常工作。
                            pose["face"] = None
                        pose["face_source"] = "face"
                    count += 1
                    now = time.monotonic()
                    if now - last_count >= 1:
                        fps = round(count / (now - last_count))
                        count = 0
                        last_count = now
                    self.frame = dict(pose, time=stamp, people=len(people), fps=fps)
        except Exception as exc:
            self.error = "姿态识别启动失败：%s" % exc
            print("[pose]", self.error)

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=2)
