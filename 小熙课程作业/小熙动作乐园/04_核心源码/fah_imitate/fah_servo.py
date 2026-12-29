# -*- coding: utf-8 -*-
"""
fah_servo.py —— 舵机驱动封装

职责：
  1. 找到动作组目录，能执行官方 .d6a 动作组（用来做「站立」）
  2. 把模型给的「关节角度」换算成 18 个舵机的脉宽，限幅后一次性下发
  3. 电脑上没有硬件时自动降级成打印模式（MOCK）

注意：整个程序只允许创建一个 rrc.Board()。
      HiwonderSDK 的 Board 会独占 /dev/ttyAMA0，多开一个就通讯失败，
      所以这里自己做动作组播放，不去 import ActionGroupControl（它会在导入时再建一个 Board）。
"""
import os
import math
import queue
import struct
import subprocess
import sys
import time
import sqlite3
import threading

import fah_config as cfg

# ------------------------------------------------------------
# 让 hiwonder 能被 import（真机上通常已经装好，这里只是兜底）
# ------------------------------------------------------------
def _ensure_sdk_path():
    candidates = [
        os.path.abspath(os.path.join(cfg.BASE_DIR, "..", "..", "HiwonderSDK")),
        "/home/pi/TonyPi/HiwonderSDK",
    ]
    for path in candidates:
        if os.path.isdir(os.path.join(path, "hiwonder")) and path not in sys.path:
            sys.path.insert(0, path)


_ensure_sdk_path()

try:
    import hiwonder.ros_robot_controller_sdk as rrc
    from hiwonder.Controller import Controller
    HAS_SDK = True
except Exception as exc:          # 电脑上跑的时候就走到这里
    rrc = None
    Controller = None
    HAS_SDK = False
    _SDK_ERROR = str(exc)
else:
    _SDK_ERROR = ""


# ------------------------------------------------------------
# 舵机表
# ------------------------------------------------------------
ROLES = {row["id"]: row["name"] for row in cfg.SERVO_TABLE}
LIMITS = {row["id"]: (row["lo"], row["hi"]) for row in cfg.SERVO_TABLE}
KINDS = {row["id"]: row["kind"] for row in cfg.SERVO_TABLE}
SIGN = {row["id"]: row["sign"] for row in cfg.SERVO_TABLE}
POSITIVE = {row["id"]: row["positive"] for row in cfg.SERVO_TABLE}
BOARD_DEVICE = "/dev/ttyAMA0"

# 舵机表按 id 索引，方便算「正方向还有多少行程」
TABLE_BY_ID = {row["id"]: row for row in cfg.SERVO_TABLE}


def travel(sid, deg):
    """某个舵机在「角度为正 / 为负」时分别还有多少脉宽行程。

    正方向的行程要按正方向那一侧算：比如左肩（sign=-1，脉宽变小=抬臂），
    +90° 能用的是 neutral-lo 这一段，而不是两侧取小。
    """
    row = TABLE_BY_ID[sid]
    neutral, lo, hi = row["neutral"], row["lo"], row["hi"]
    if deg >= 0:
        return (neutral - lo) if SIGN[sid] < 0 else (hi - neutral)
    return (hi - neutral) if SIGN[sid] < 0 else (neutral - lo)

LEG_IDS = [sid for sid in KINDS if KINDS[sid] == "leg"]
HEAD_IDS = [sid for sid in KINDS if KINDS[sid] == "head"]
ARM_IDS = [sid for sid in KINDS if KINDS[sid] == "arm"]


def deg_limit(sid):
    kind = KINDS.get(sid)
    if kind == "leg":
        return cfg.LEG_MAX_DEG
    if kind == "head":
        return cfg.HEAD_MAX_DEG
    return cfg.ARM_MAX_DEG


def find_action_dir():
    for path in cfg.ACTION_DIR_CANDIDATES:
        path = os.path.abspath(path)
        if os.path.isfile(os.path.join(path, "stand.d6a")):
            return path
    return None


class ServoDriver(object):
    def __init__(self, mock=None, robot=None):
        self.mock = False if robot else cfg.MOCK_SERVO if mock is None else bool(mock)
        self.robot = robot
        self.simulate = self.mock
        self.lock = threading.RLock()
        self.board = robot
        self.ctl = None
        self.action_dir = find_action_dir()
        self.current = dict(cfg.STAND_POSE)
        self.last_error = ""

        if not self.simulate and self.robot is None:
            self._open_board()

    def _open_board(self):
        if not HAS_SDK:
            self.last_error = "缺少 Hiwonder SDK 或其依赖：%s" % _SDK_ERROR
            self.mock = True
            return
        try:
            # 位置查询自行限制等待时间，避免官方 SDK 因空闲读超时关闭端口。
            self._check_port_owner()
            self.board = rrc.Board(device=BOARD_DEVICE, timeout=None)
            self._claim_port()
            self.ctl = Controller(self.board)
            self.board.enable_reception()
            self.last_error = ""
            self.mock = False
            print("[servo] 已独占舵机串口")
        except Exception as exc:
            if self.board is not None:
                self.board.port.close()
                self.board = None
            self.last_error = str(exc)
            self.mock = True
            print("[servo] 舵机串口不可用：%s" % exc)

    def _check_port_owner(self):
        if not sys.platform.startswith("linux"):
            return
        result = subprocess.run(["fuser", BOARD_DEVICE], capture_output=True,
                                text=True, timeout=2)
        if any(pid.isdigit() and int(pid) != os.getpid() for pid in result.stdout.split()):
            raise RuntimeError("舵机串口已被其他程序占用，请关闭 VNC 里的 TonyPi 动作编辑器后再点")

    def _claim_port(self):
        if sys.platform.startswith("linux"):
            import fcntl
            import termios

            fcntl.ioctl(self.board.port.fileno(), termios.TIOCEXCL)
            self._check_port_owner()

    # --------------------------------------------------------
    # 动作组
    # --------------------------------------------------------
    def play_action(self, name, frame_range=None):
        self._require_output()
        if not self.action_dir:
            raise RuntimeError("没找到 ActionGroups 目录，检查 fah_config.ACTION_DIR_CANDIDATES")
        path = os.path.join(self.action_dir, name + ".d6a")
        if not os.path.isfile(path):
            raise RuntimeError("没有这个动作组：%s" % path)

        con = sqlite3.connect(path)
        try:
            cur = con.cursor()
            cur.execute("select * from ActionGroup order by 1")
            rows = cur.fetchall()
        finally:
            con.close()

        if frame_range:
            first, last = frame_range
            rows = rows[first - 1:last]
        if not rows:
            raise RuntimeError("动作组没有可播放的帧：%s" % name)

        if not self.mock and self.robot is None:
            candidates = [sid for sid in LIMITS
                          if self._uses_bus(sid) and all(sid + 1 < len(row) for row in rows)]

            def excursion(sid):
                return max(abs(int(row[sid + 1]) - self.current[sid]) for row in rows)

            if candidates:
                self.read_position(max(candidates, key=excursion))

        for row in rows:
            use_time = max(0.02, float(row[1]) / 1000.0)
            pose = dict(enumerate(map(int, row[2:]), 1))
            if not cfg.LEGS_ENABLED:
                pose.update({sid: cfg.STAND_POSE[sid] for sid in LEG_IDS})
            pairs = [[sid, pulse] for sid, pulse in pose.items()
                     if sid in LIMITS and self._uses_bus(sid)]
            with self.lock:
                if not self.mock and pairs:
                    self.board.bus_servo_set_position(use_time, pairs)
                self.current.update(pairs)
            time.sleep(min(use_time, 0.15) if self.mock else use_time)
        return len(rows)

    def stand(self):
        """回站立位。返回这次到底动了多少，方便页面如实显示。

        注意：如果机器人本来就站着，这里发出去的就是同一组脉宽，
        舵机不会动，看起来像“没反应”，其实是没得可回。
        """
        # 上一次下发的姿势离站立位有多远
        max_dev = 0
        for sid, val in self.current.items():
            base = cfg.STAND_POSE.get(sid, val)
            max_dev = max(max_dev, abs(int(val) - int(base)))

        if self.action_dir:
            frames = self.play_action("stand")
            if cfg.HEAD_MODE == "pwm":
                self._apply_head_pwm(cfg.STAND_POSE, 600)
                self.current.update({sid: cfg.STAND_POSE[sid] for sid in HEAD_IDS})
                if not self.mock:
                    time.sleep(0.6)
        else:
            frames = 0
            self.apply(cfg.STAND_POSE, duration_ms=600)
            if not self.mock:
                time.sleep(0.6)
        arms_verified = False
        checked_arms = 0
        if not self.mock:
            # 下发动作组没有到位回执，单独核对容易出现站立偏差的肩、肘。
            time.sleep(0.12)
            positions = self.robot.joint_positions() if self.robot else None
            for sid in (6, 7, 8, 14, 15, 16):
                if positions is not None and sid not in positions:
                    continue
                measured = self.read_position(sid) if positions is None else positions[sid]
                target = self.current[sid]
                if abs(measured - target) > 25:
                    self.last_error = "站直时 %d 号%s未到位（目标 %d，实测 %d）" % (
                        sid, ROLES[sid], target, measured)
                    raise RuntimeError(self.last_error)
                checked_arms += 1
            arms_verified = checked_arms == 6

        info = {"frames": frames, "max_dev": max_dev, "changed": max_dev > 8,
                "arms_verified": arms_verified, "checked_arms": checked_arms}
        print("[servo] 回站立位：%d 帧，之前偏离 %d" % (frames, max_dev))
        return info

    # --------------------------------------------------------
    # 角度 → 脉宽
    # --------------------------------------------------------
    def clamp_pulse(self, sid, value):
        lo, hi = LIMITS.get(sid, (0, 1000))
        return max(lo, min(hi, int(round(value))))

    def pulses_from_degrees(self, degrees):
        """模型给的关节角度（±度）→ 脉宽。缺的关节按站立位。"""
        out = {}
        for row in cfg.SERVO_TABLE:
            sid = row["id"]
            try:
                deg = float(degrees.get(str(sid), degrees.get(sid, 0)) or 0)
            except (TypeError, ValueError):
                deg = 0.0
            if not math.isfinite(deg):
                deg = 0.0
            lim = deg_limit(sid)
            deg = max(-lim, min(lim, deg))
            pulse = row["neutral"] + SIGN[sid] * deg * travel(sid, deg) / 90.0
            out[sid] = self.clamp_pulse(sid, pulse)
        return out

    def sanitize(self, targets):
        """把一组脉宽补全并限幅。"""
        safe = {}
        for raw_id, raw_val in (targets or {}).items():
            try:
                sid = int(str(raw_id).replace("ID", "").replace("id", "").strip())
            except (TypeError, ValueError, OverflowError):
                continue
            if sid not in LIMITS:
                continue
            try:
                safe[sid] = self.clamp_pulse(sid, float(raw_val))
            except (TypeError, ValueError):
                continue

        for sid in LIMITS:
            safe.setdefault(sid, cfg.STAND_POSE.get(sid, 500))

        if not cfg.LEGS_ENABLED:
            for sid in LEG_IDS:
                safe[sid] = cfg.STAND_POSE.get(sid, 500)
        if cfg.HEAD_MODE == "none":
            for sid in HEAD_IDS:
                safe[sid] = cfg.STAND_POSE.get(sid, 500)
        return safe

    # --------------------------------------------------------
    # 下发
    # --------------------------------------------------------
    def _require_output(self):
        if self.robot is not None:
            return
        if self.mock and not self.simulate:
            with self.lock:
                if self.mock:
                    self._open_board()
                if self.mock:
                    raise RuntimeError("舵机控制器不可用：%s" % self.last_error)
        if not self.mock and not self.board.port.is_open:
            self.last_error = "舵机控制板串口已断开，请检查连接后重启动作服务"
            raise RuntimeError(self.last_error)

    def _uses_bus(self, sid):
        if self.robot is not None:
            return 1 <= sid <= 16
        return KINDS[sid] != "head" or cfg.HEAD_MODE == "bus"

    def read_position(self, sid):
        """读取真机位置，区分控制板收到指令和舵机实际响应。"""
        with self.lock:
            self._require_output()
            replies = self.board.bus_servo_queue
            for attempt in range(3):
                if attempt:
                    time.sleep(0.05)
                while not replies.empty():
                    replies.get_nowait()
                self.board.buf_write(rrc.PacketFunction.PACKET_FUNC_BUS_SERVO, [0x05, sid])
                deadline = time.monotonic() + 0.25
                while time.monotonic() < deadline:
                    try:
                        reply = replies.get(timeout=max(0, deadline - time.monotonic()))
                    except queue.Empty:
                        break
                    if len(reply) == 5 and tuple(reply[:2]) == (sid, 0x05):
                        if reply[2] == 0:
                            self.last_error = ""
                            return struct.unpack_from("<h", reply, 3)[0]
                        break
        self.last_error = "3 次回读均失败：%d 号总线舵机，请检查该舵机的供电及总线接头" % sid
        raise RuntimeError(self.last_error)

    def apply(self, targets, duration_ms=None, head_only=False):
        self._require_output()
        duration_ms = int(duration_ms or cfg.MOVE_TIME_MS)
        safe = self.sanitize(targets)

        bus_pairs = [[sid, safe[sid]] for sid in sorted(safe)
                     if self._uses_bus(sid) and (not head_only or sid in HEAD_IDS)]

        with self.lock:
            if self.mock:
                print("[servo][MOCK] " + ", ".join(
                    "%d=%d" % (sid, safe[sid]) for sid in sorted(safe)))
            else:
                try:
                    if bus_pairs:
                        if self.robot is None:
                            sid, _ = max(bus_pairs, key=lambda pair: abs(pair[1] - self.current[pair[0]]))
                            self.read_position(sid)
                        self.board.bus_servo_set_position(duration_ms / 1000.0, bus_pairs)
                    if cfg.HEAD_MODE == "pwm":
                        self._apply_head_pwm(safe, duration_ms)
                except Exception as exc:
                    self.last_error = str(exc)
                    raise RuntimeError("舵机指令发送失败：%s" % exc) from exc

            if head_only:
                self.current.update({sid: safe[sid] for sid in HEAD_IDS})
            else:
                self.current.update(safe)

        return safe

    def _apply_head_pwm(self, safe, duration_ms):
        if not self.ctl and self.robot is None:
            return

        def to_us(sid, center, rng):
            row = TABLE_BY_ID[sid]
            offset = safe[sid] - row["neutral"]
            span = row["hi"] - row["neutral"] if offset >= 0 else row["neutral"] - row["lo"]
            pwm_span = rng[1] - center if offset >= 0 else center - rng[0]
            fraction = offset / (span * cfg.HEAD_MAX_DEG / 90.0)
            return int(round(center + max(-1.0, min(1.0, fraction)) * pwm_span))

        pan = to_us(17, cfg.HEAD_PWM_PAN_CENTER, cfg.HEAD_PWM_PAN_RANGE)
        tilt = to_us(18, cfg.HEAD_PWM_TILT_CENTER, cfg.HEAD_PWM_TILT_RANGE)
        self.board.pwm_servo_set_position(
            duration_ms / 1000.0,
            [[cfg.HEAD_PWM_PAN_ID, pan], [cfg.HEAD_PWM_TILT_ID, tilt]],
        )

    # --------------------------------------------------------
    # 给前端看的说明
    # --------------------------------------------------------
    def describe(self, safe, degrees=None):
        rows = []
        for sid in sorted(safe):
            row = {"id": sid, "role": ROLES.get(sid, "?"), "kind": KINDS.get(sid, "?"),
                   "neutral": cfg.STAND_POSE.get(sid, 500), "target": safe[sid],
                   "delta": safe[sid] - cfg.STAND_POSE.get(sid, 500),
                   "enabled": (KINDS.get(sid) != "leg" or cfg.LEGS_ENABLED)
                              and (KINDS.get(sid) != "head" or cfg.HEAD_MODE != "none")}
            if degrees:
                try:
                    row["deg"] = round(float(degrees.get(str(sid), degrees.get(sid, 0)) or 0), 1)
                except (TypeError, ValueError):
                    row["deg"] = 0
            rows.append(row)
        return rows

    def close(self):
        with self.lock:
            if self.board is not None and self.robot is None:
                self.board.enable_reception(False)
                if self.board.port.is_open:
                    self.board.port.cancel_read()
                    self.board.port.close()
