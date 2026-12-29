"""本地游戏会话。每次仅一个线程可以给机器人下指令，识别线程不排队。"""
from collections import deque
import math
import secrets
from statistics import median
import threading
import time

from fah_config import HEAD_PWM_PAN_ID
from fah_moves import (DEFAULT_TURNS, GAITS, HEAD_TASKS, HOME, POSES, RAISE_TASKS, ROUNDS,
                       TURNS, TURN_COUNTS, HeadTracker, StepDetector, arm_targets, head_pose,
                       head_targets, load_gaits, make_quiz, praise_for_round, score_pose)
from fah_pose import PoseStream, clamp
from fah_robot import RobotConnectionError

HEARTBEAT = 1.8
FRAME_GAP = 0.38
IDLE_PROBE = 2.0
ARM_JOINTS = ((14, 15, 16), (6, 7, 8))
READABLE_ARMS = {6, 7, 8, 14, 15}


class Cancelled(Exception):
    pass


def visible_arms(frame):
    arms = frame.get("arms")
    return (arms[:2], arms[2:]) if arms else frame.get("arm_parts", (None, None))


class ArmMonitor:
    """静止后异步核对手臂。一次只读一组，目标变了就丢弃旧回包。"""
    def __init__(self, robot):
        self.robot = robot
        self.thread = None
        self.result = None
        self.revision = 0
        self.due = None
        self.next_read = 0
        self.suspect = set()
        self.blocked = set()
        self.unavailable = False
        self.warning = ""

    def changed(self, moving=True):
        self.revision += 1
        self.suspect.clear()
        if not self.unavailable and not self.blocked:
            self.warning = ""
        self.due = time.monotonic() + 1.1 if moving else None

    def _read(self, revision):
        try:
            positions = self.robot.joint_positions()
        except (RuntimeError, OSError):
            positions = None
        self.result = revision, positions

    def poll(self, targets):
        if self.unavailable or self.blocked:
            return
        now = time.monotonic()
        if self.thread:
            if self.thread.is_alive():
                return
            self.thread = None
            revision, measured = self.result
            if not measured or not READABLE_ARMS.issubset(measured):
                # 原厂读串口会阻塞。发生超时后不再叠加新的全身回读请求。
                self.unavailable = True
                self.warning = "位置回读暂不可用，跟随仍在运行，请观察真机。"
                return
            if revision == self.revision:
                off = {sid for sid, value in targets.items()
                       if sid in measured and abs(measured[sid] - value) > 48}
                self.blocked = self.suspect & off
                if self.blocked:
                    ids = "、".join(map(str, sorted(self.blocked)))
                    self.warning = "%s 号舵机连续两次没跟上，已暂停该关节和行走。请停止后检查。" % ids
                    return
                self.suspect = off
                if off:
                    self.due = now + 0.7
                    self.warning = "关节位置暂时有偏差，正在复核。"
                else:
                    self.warning = ""
        if self.due is None or now < self.due or (not self.suspect and now < self.next_read):
            return
        self.due = None
        self.next_read = now + 5
        self.thread = threading.Thread(target=self._read, args=(self.revision,),
                                       name="fah-arm-read", daemon=True)
        self.thread.start()


def needs_player(frame, head=False):
    if not frame:
        return "等一等，正在找画面"
    if frame.get("people", 0) > 1:
        return "一次请一位小朋友入镜"
    if not frame.get("people"):
        return "请站到画面中间"
    if frame.get("arms") is None:
        return "退后一点，让肩膀、手肘和双手都入镜"
    if head and frame.get("face") is None:
        return "看向镜头，让我看到你的脸"
    return ""


class Games:
    def __init__(self, app):
        self.app = app
        self.vision = PoseStream(app.camera)
        self.gaits = load_gaits(getattr(app.servo, "action_dir", None))
        self.session = None
        self.preview = None
        self.lock = threading.Lock()

    def start(self, options):
        mode, action = options.get("mode"), options.get("action")
        level = options.get("level", 1)
        if mode not in ("mirror", "copy", "manual") or type(level) != int or not 1 <= level <= 3:
            return 400, {"error": "请选择游戏和难度"}
        turns = options.get("turn_steps", DEFAULT_TURNS)
        if type(turns) is not int or turns not in TURN_COUNTS:
            return 400, {"error": "每次转向可选 1、2、3 或 5 次"}
        if not self.app.robot and not self.app.servo.simulate:
            return 409, {"error": "请在电脑双击 fah_start.bat 连接 TonyPi"}
        if mode == "manual":
            if not isinstance(action, str) or action not in (*POSES, *GAITS):
                return 400, {"error": "没有这个动作"}
            if action in (*HEAD_TASKS, "center") and options.get("head") is not True:
                return 409, {"error": "请先开启头部动作"}
            if action in GAITS and options.get("walk") is not True:
                return 409, {"error": "请先开启行走"}
        elif self.vision.error or (self.app.camera.mock and self.app.robot):
            return 409, {"error": self.vision.error or "请连接真实摄像头"}
        with self.lock:
            if not self.app.busy.acquire(False):
                return 409, {"error": "正在做动作，请先停止或等动作结束"}
            self.app.pose_token += 1  # 使旧页面的延时回位失效
            self.preview = None
            session = Session(self, mode, action, level, options)
            self.session = session
            try:
                threading.Thread(target=session.run, name="fah-game", daemon=True).start()
            except Exception:
                self.session = None
                self.app.busy.release()
                raise
            return 200, {"ok": True, "id": session.id}

    def _preview_turn(self, frame, reset):
        """在空闲页复用跟随判定。只返回识别结果，不创建控制会话。"""
        if reset or self.preview is None:
            self.preview = StepDetector()
        steps = self.preview
        people = frame.get("people", 0)
        body = frame.get("body")
        result = dict(goal=round(math.degrees(steps.TURN)), angle=None, intent=None)
        if people != 1 or not body:
            if people > 1:
                steps.reset()
            else:
                steps.interrupted()
            result["status"] = "请单人入镜" if people > 1 else "请让双肩出现在画面里"
            return result
        stamp = frame["time"]
        result["intent"] = steps.update(body, stamp)
        if steps.base:
            result["angle"] = steps.angle
        result["status"] = steps.status
        result["rearming"] = steps.rearming
        return result

    def poll(self, owner, preview=None):
        self.vision.watch()
        frame = self.vision.latest()
        with self.lock:
            s = self.session
            if s and s.id == owner and s.state["active"]:
                now = time.monotonic()
                if now - s.heartbeat > HEARTBEAT:
                    s.cancel.set()
                else:
                    s.heartbeat = now
                    s.connected.set()
            game = s.state if s else {"active": False, "phase": "idle"}
            demo = None
            if not game["active"] and preview in ("turn", "reset"):
                demo = self._preview_turn(frame, preview == "reset")
        return {"ok": True, "game": game, "pose": frame, "turn_preview": demo,
                "camera_error": self.app.camera.error,
                "problem": self.vision.error or self.app.camera.error}

    def stop(self, owner=None):
        with self.lock:
            s = self.session
            if s and (owner is None or owner == s.id):
                s.cancel.set()
        return {"ok": True}

    def close(self):
        self.stop()
        self.vision.close()


class Session:
    def __init__(self, games, mode, action, level, options):
        self.app, self.vision = games.app, games.vision
        self.gaits = games.gaits
        self.robot = self.app.robot
        self.id = secrets.token_hex(16)
        self.mode, self.action, self.level = mode, action, level
        self.head = options.get("head") is True
        self.walk = options.get("walk") is True and mode != "copy"
        self.turn_steps = options.get("turn_steps", DEFAULT_TURNS) if self.walk else 1
        self.back_steps = 2 if self.walk and mode == "mirror" and options.get("back_steps") == 2 else 1
        self.ai = options.get("ai") is True and not self.app.mock_qwen
        self.connected = threading.Event()
        self.cancel = threading.Event()
        self.heartbeat = time.monotonic()
        self.state = dict(active=True, mode=mode, phase="init", title="准备中",
                          hint="正在连接小熙", pose=HOME, commands=0, level=level,
                          head=self.head, walk=self.walk, back_steps=self.back_steps, turn_steps=self.turn_steps,
                          simulation=self.robot is None)
        self.arm_sent = {}
        self.verify_at = None
        self.pwm_sent = {}
        self.next_pwm = 0
        self.monitor = ArmMonitor(self.robot) if self.robot and self.mode == "mirror" else None
        self.refresh = set()
        self.last_contact = 0
        self.base_face = None
        self.face_samples = deque(maxlen=32)
        self.block_until = 0.0

    def show(self, **props):
        self.state = {**self.state, **props}

    def check(self):
        if self.cancel.is_set() or time.monotonic() - self.heartbeat > HEARTBEAT:
            raise Cancelled
        if self.mode != "manual" and self.vision.error:
            raise RuntimeError(self.vision.error)

    def pause(self, seconds):
        deadline = time.monotonic() + seconds
        while True:
            self.check()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            self.cancel.wait(min(remaining, 0.08))

    def run(self):
        result = dict(phase="done", title="已停止", hint="可以重新开始")
        try:
            self.vision.track_head = self.head and self.mode != "manual"
            # 必须等启动页收到会话号并开始心跳。单独一个请求不能启动动作。
            while not self.connected.wait(0.04):
                self.check()
            self.check()
            if self.robot and self.mode != "mirror":
                problem = self.robot.status()
                if problem:
                    raise RuntimeError(problem)
                self.app.servo.last_error = ""
            if self.mode == "manual":
                result = self.manual()
            elif self.mode == "mirror":
                self.mirror()
            else:
                result = self.copy()
        except Cancelled:
            result = dict(phase="stop", title="已停止", hint="已取消后续动作。可以重新开始。")
        except Exception as exc:
            result = dict(phase="error", title="游戏暂停", hint=str(exc))
            print("[game]", exc)
        finally:
            # RunAction 会异步播放，一个动作结束前绝不放开控制权。
            self.vision.track_head = False
            remaining = self.block_until - time.monotonic()
            if remaining > 0:
                self.show(phase="settle", title="正在收步", hint="已取消后续动作，等待当前一步落地")
                time.sleep(remaining)
            self.show(active=False, progress=0, **result)
            self.app.busy.release()

    def drive(self, pose, arms=True, head=False, smooth=False, parts=None, stamp=None):
        """手臂限制单次增量，云台由控制板按目标和时长完成一次连续插值。"""
        for is_head, enabled in ((False, arms), (True, head and self.head)):
            if not enabled:
                continue
            self.check()
            if is_head and smooth and time.monotonic() < self.next_pwm:
                continue
            desired = head_targets(pose) if is_head else arm_targets(pose)
            if self.mode != "manual":
                live = self.vision.latest()
                if live.get("people") != 1:
                    continue
                if stamp is not None and time.monotonic() - stamp > FRAME_GAP:
                    continue
                if is_head:
                    if not live.get("face"):
                        continue
                elif parts is not None:
                    for joints, seen, now in zip(ARM_JOINTS, parts, visible_arms(live)):
                        if not (seen and now):
                            for sid in joints:
                                desired.pop(sid)
                elif not live.get("arms"):
                    continue
            sent = self.pwm_sent if is_head else self.arm_sent
            neutral = head_targets(HOME) if is_head else arm_targets(HOME)
            command = {}
            for joint, pulse in desired.items():
                if not is_head and self.monitor and joint in self.monitor.blocked:
                    continue
                previous = sent.get(joint, neutral[joint])
                delta = pulse - previous
                threshold = 8
                if is_head:
                    threshold = 7 if pulse == neutral[joint] else 17
                if smooth and joint in sent and joint not in self.refresh and abs(delta) < threshold:
                    continue
                limit = 40 if joint in (6, 14) else 60
                command[joint] = previous + clamp(delta, -limit, limit) if smooth and not is_head else pulse
            if not command:
                continue
            duration = 0.7
            if smooth and is_head:
                travel = max(abs(value-sent.get(sid, neutral[sid])) for sid,value in command.items())
                duration = round(clamp(.11 + travel/1250, .17, .48), 3)
                if not sent:
                    duration = max(duration, .32)
            elif smooth:
                duration = .125 if sent else .5
            if self.robot:
                fn = self.robot.pwm_servo_set_position if is_head else self.robot.bus_servo_set_position
                fn(duration, list(command.items()))
                self.last_contact = time.monotonic()
                self.show(commands=self.state["commands"] + 1)
            sent.update(command)
            self.refresh.difference_update(command)
            if is_head:
                self.next_pwm = time.monotonic() + duration
                self.show(head_commands=self.state.get("head_commands", 0)+1,
                          head_pan=round(pose[4]*100) if HEAD_PWM_PAN_ID in command else self.state.get("head_pan"))
            else:
                self.app.servo.current.update(command)
                if self.monitor:
                    self.monitor.changed()
                elif self.mode != "mirror":
                    self.verify_at = time.monotonic() + max(duration + 0.18, 0.55)
                    self.show(verified=0)
        self.show(pose=pose)

    def verify_arms(self):
        """只在指令稳定后回读一次，避免在连续跟随时让回读阻塞发送。"""
        if not self.robot or self.verify_at is None or time.monotonic() < self.verify_at:
            return
        self.check()
        measured = self.robot.joint_positions()
        checked = [sid for sid in self.arm_sent if sid in measured]
        if not READABLE_ARMS.issubset(checked):
            raise RuntimeError("手臂舵机回读不完整，请检查控制板和供电")
        off = [str(sid) for sid in checked if abs(measured[sid] - self.arm_sent[sid]) > 48]
        if off:
            raise RuntimeError("舵机 %s 位置偏差过大，请检查供电和控制器占用" % "、".join(off))
        self.verify_at = None
        self.show(verified=len(checked))

    def _play_group(self, action, seconds):
        # RunAction 连忙碌时也可能应答成功，超时也不能重发或覆盖正在进行的步伐。
        try:
            if self.robot:
                self.robot.play_once(action)
                self.last_contact = time.monotonic()
                self.show(commands=self.state["commands"] + 1)
        finally:
            self.block_until = time.monotonic() + seconds + .22

    def _finish_back(self):
        # 原厂 back_fast 结束时仍是迈步姿势。切换到 stand 时 SDK 自动先执行
        # 一次 back_end。即使中途按停止，也只完成这次收步，不再后退。
        self.show(phase="settle", title="后退收步", hint="等小熙站稳再继续")
        remaining = self.block_until - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)
        _, action, seconds = self.gaits["stand"]
        self._play_group(action, self.gaits["back_end"][2] + seconds)
        self.pause(max(0, self.block_until - time.monotonic()))

    def gait(self, name):
        if not self.walk or name not in GAITS:
            raise RuntimeError("行走尚未开启或动作无效")
        count = self.turn_steps if name in TURNS else self.back_steps if name == "back" else 1
        self.show(gait_note="", verified=0)
        self.arm_sent.clear()
        self.verify_at = None
        if self.monitor:
            self.monitor.changed(moving=False)

        def visible():
            if self.mode != "mirror":
                return True
            frame = self.vision.latest()
            return frame.get("people") == 1 and bool(frame.get("body"))

        lost = pending_back = False
        try:
            for index in range(1, count + 1):
                self.check()
                if lost or not visible():
                    self.show(gait_note="没看清单人双肩，已取消剩余动作")
                    return
                label, action, seconds = self.gaits[name]
                if name == "back" and index == 1:
                    seconds += self.gaits["back_start"][2]
                if count > 1:
                    label = "%s %d / %d" % ("快速后退" if name == "back" else label, index, count)
                hint = "按停止可取消后续动作" if index < count else "等小熙站稳再继续"
                self.show(phase="gait", title=label, pose=HOME, hint=hint, action_group=action)
                self.check()
                # 仅对明确应答的后退收步。指令结果不明时不能追加新指令。
                pending_back = False
                self._play_group(action, seconds)
                pending_back = name == "back"
                if self.robot:
                    self.show(last_step=label, step_commands=self.state.get("step_commands", 0)+1)
                while time.monotonic() < self.block_until:
                    self.pause(.05)
                    lost = lost or not visible()
        finally:
            if pending_back:
                self._finish_back()
        self.app.servo.current.update(arm_targets(HOME))

    def manual(self):
        action = self.action
        hint = "原厂接口已接收，请观察真机"
        if action in GAITS:
            self.gait(action)
            if self.robot:
                hint = "已发送 %d 次步伐指令%s，请观察真机" % (
                    self.state["step_commands"], "和收步指令" if action == "back" else "")
        else:
            label, pose = POSES[action]
            head = action in (*HEAD_TASKS, "center")
            self.show(phase="manual", title=label, hint="请观察机器人")
            self.drive(pose, arms=not head, head=head)
            self.pause(1.0)
            if self.robot and not head:
                self.verify_arms()
                hint = "已回读 %d 个手臂关节" % self.state["verified"]
                if self.state["verified"] < len(self.arm_sent):
                    hint += "，16 号肩部请看真机"
        if not self.robot:
            hint = "模拟模式，未向机器人发送指令"
        return dict(phase="done", title="动作已发送" if self.robot else "预览结束", hint=hint)

    def sample_face(self, frame, preparing=False):
        if not self.head or (self.base_face is not None and not preparing):
            return
        # 准备期一直更新正脸基准，避免点击开始时看向一侧被锁作正面。
        self.base_face = None
        face = frame.get("face")
        if not face or abs(face[0]) > math.radians(10):
            self.face_samples.clear()
            return
        stamp = frame["time"]
        if self.face_samples and stamp-self.face_samples[-1][0] > .3:
            self.face_samples.clear()
        self.face_samples.append((stamp, face))
        while len(self.face_samples) > 3 and stamp-self.face_samples[1][0] >= .35:
            self.face_samples.popleft()
        if len(self.face_samples) >= 3 and stamp-self.face_samples[0][0] >= .35:
            axes = list(zip(*(sample for _,sample in self.face_samples)))
            if all(max(axis)-min(axis) < math.radians(6) for axis in axes):
                self.base_face = [median(axis) for axis in axes]

    def calibrate(self, steps=None):
        self.show(phase="ready", title="先站好，看看我", hint="正对镜头，双手自然放下", progress=0)
        start, last = 0, time.monotonic()
        while True:
            self.pause(0.04)
            frame = self.vision.latest()
            issue = needs_player(frame, self.head)
            if self.mode == "mirror" and frame.get("people") == 1:
                # 转肩和头部跟随不依赖腕、膝、脚踝是否同时入镜。
                if (self.walk and frame.get("body")) or (self.head and frame.get("face")):
                    issue = ""
            if not issue and frame.get("arms") and max(*frame["arms"][::2], *frame.get("swing", (0, 0))) > 40:
                issue = "双手放到身体两侧，准备开始"
            if issue:
                self.show(hint=issue, progress=0)
                start = 0
                continue
            stamp = frame["time"]
            if stamp <= last:
                continue
            if not start or stamp - last > FRAME_GAP:
                start = stamp
                self.face_samples.clear()
                self.base_face = None
                if steps:
                    steps.reset()
            last = stamp
            if steps and steps.base is None:
                steps.update(frame.get("body"), stamp)
            self.sample_face(frame, preparing=True)
            self.show(hint="很好，保持一下", progress=min(100, round(100*(stamp-start)/0.6)))
            if stamp-start >= 0.6:
                if self.mode == "copy" and self.head and self.base_face is None:
                    self.show(hint="请平视镜头，头部保持不动")
                    continue
                return stamp

    def mirror_link(self, problem=""):
        """断线时只尝试 echo。持有原会话和操作锁，不会补发上一次动作。"""
        if not self.robot:
            return False
        attempts = 0
        while True:
            self.check()
            if problem:
                attempts += 1
                if attempts == 1:
                    print("[mirror] 暂停输出，等待原厂接口恢复", problem)
                self.show(phase="reconnect", title="正在重新连接小熙",
                          hint="已保留跟随，连接恢复后继续。无需再点开始。",
                          progress=0, retry=attempts)
                self.pause(min(2.0, 0.35 * attempts))
            problem = self.robot.status()
            self.check()
            if not problem:
                self.last_contact = time.monotonic()
                self.app.servo.last_error = ""
                if attempts:
                    # 步伐超时无法判断是否已执行。等单步结束，丢弃组合的后半段。
                    self.pause(max(0, self.block_until - time.monotonic()))
                    self.refresh.update(arm_targets(HOME))
                    self.refresh.update(head_targets(HOME))
                    self.monitor.changed(moving=False)
                    self.show(phase="wait", title="连接已恢复", hint="正在获取新动作", retry=0)
                return bool(attempts)

    def mirror(self):
        self.mirror_link()
        steps = StepDetector()
        last = self.calibrate(steps if self.walk else None)
        self.show(progress=0)
        head_tracker = HeadTracker()
        histories = [deque(maxlen=3), deque(maxlen=3)]
        smooth = list(HOME)
        fresh = True
        while True:
            self.pause(0.035)
            # 静止时舵机会保持位置。用低频只读探测区分静止和断线。
            if self.robot and time.monotonic() - self.last_contact >= IDLE_PROBE:
                if self.mirror_link():
                    steps.resume_after_disconnect()
                    fresh = True
                    last = time.monotonic()
                continue

            frame = self.vision.latest()
            parts = visible_arms(frame)
            face = self.head and frame.get("face")
            body = self.walk and frame.get("body")
            if frame.get("people") != 1 or not (any(parts) or face or body):
                if frame.get("people",0) > 1:
                    steps.reset()
                else:
                    steps.interrupted()
                head_tracker = HeadTracker()
                fresh = True
                self.show(phase="wait", title="跟随仍在，等你入镜", hint=needs_player(frame),
                          shoulder_angle=None, size_change=None, head_angle=None, walk_status="等待入镜")
                continue
            stamp = frame["time"]
            if stamp - last < 0.065:
                continue
            if stamp - last > FRAME_GAP:
                fresh = True
                steps.reset()
            last = stamp
            if self.monitor:
                self.monitor.poll(self.arm_sent)
                self.show(warning=self.monitor.warning)
            walking = self.walk and not (self.monitor and self.monitor.blocked)
            if walking and not body:
                steps.interrupted()
            intent = steps.update(body, stamp) if walking and body else None
            walk_status = steps.status
            if steps.candidate in TURNS and self.turn_steps > 1:
                walk_status = "%s %d 次，保持一下" % (GAITS[steps.candidate][0], self.turn_steps)
            elif steps.candidate == "back" and self.back_steps == 2:
                walk_status = "后退两步，保持一下"
            self.sample_face(frame)
            head = head_tracker.update(face, self.base_face, stamp) if self.head else None
            sensed_head = (round(math.degrees(face[0]-self.base_face[0]))
                           if face and self.base_face is not None else None)
            self.show(shoulder_angle=steps.angle if walking and body and steps.base else None,
                      size_change=steps.scale if walking and body and steps.base else None,
                      walk_status=walk_status if walking else "关节保护，行走暂停" if self.walk else "",
                      head_angle=sensed_head, head_source=frame.get("face_source","pose"),
                      head_ready=self.base_face is not None)
            try:
                if intent:
                    self.gait(intent)
                    fresh = True
                    last = time.monotonic()
                    continue
                hint = "换个姿势试试，我会一直跟着你"
                if walking:
                    hint = walk_status
                elif self.head and self.base_face is None:
                    hint = "先平视镜头，等头部准备好"
                elif self.head and not face:
                    hint = "没看清脸，头部跟随已暂停"
                elif not all(parts) and not face:
                    hint = "只跟随看得清的部位，露出双手即可恢复双臂跟随"
                self.show(phase="mirror", title="我在跟着你", hint=hint)
                # 不让一次错误的腕点触发屈肘。左右侧独立处理，遮挡时保持该侧。
                swing = frame.get("swing", (0, 0))
                for side, part in enumerate(parts):
                    history = histories[side]
                    if fresh or not part:
                        history.clear()
                    if not part:
                        continue
                    history.append((*part, swing[side]))
                    for index, samples in zip((2*side, 2*side+1, 6+side), zip(*history)):
                        value = median(samples)
                        smooth[index] += (1.0 if fresh else 0.60)*(value-smooth[index])
                if head is not None:
                    smooth[4:6] = head
                fresh = False
                self.drive(smooth.copy(), arms=any(parts), head=head is not None, smooth=True,
                           parts=parts, stamp=stamp)
            except RobotConnectionError as exc:
                # 只有传输中断可以自动恢复。控制板明确拒绝指令时仍需停止并报错。
                if steps.rearming:
                    self.show(gait_note="上一步通信中断，已取消后续动作")
                steps.resume_after_disconnect()
                self.mirror_link(str(exc))
                last = time.monotonic()
                fresh = True

    def practice(self, task):
        """仅用轮到孩子之后的连续新帧，丢失时停表。举手可以更快过关。"""
        title = POSES[task][0]
        hold, early = (.28, 85) if task in RAISE_TASKS else (.40, 88)
        self.show(phase="try", title=title, hint="轮到你啦，保持一下", progress=0, seconds=6)
        start = time.monotonic()
        last = elapsed = best = 0
        window = deque()
        while elapsed < 6:
            self.pause(0.035)
            frame = self.vision.latest()
            is_head = task in HEAD_TASKS
            issue = needs_player(frame, is_head)
            if issue:
                window.clear()
                last = 0
                self.show(hint=issue, progress=0)
                continue
            stamp = frame["time"]
            if stamp <= start or stamp == last:
                continue
            if not last or stamp - last > FRAME_GAP:
                window.clear()
            else:
                elapsed += stamp - last
            last = stamp
            face = head_pose(frame["face"], self.base_face) if is_head else None
            value = score_pose(task, frame["arms"], face, frame.get("swing", (0, 0)),
                               frame.get("wrist_heights"))
            window.append((stamp, value))
            while len(window) > 3 and stamp - window[1][0] >= hold:
                window.popleft()
            if len(window) >= 3 and stamp - window[0][0] >= hold:
                best = max(best, round(sum(item[1] for item in window) / len(window)))
            self.show(progress=value, seconds=max(0, round(6-elapsed, 1)),
                      hint="好，保持一下" if value >= 78 else "跟我做，慢慢来")
            if best >= early:
                break
        return best

    def wait_for_player(self, task):
        while True:
            self.check()
            hint = needs_player(self.vision.latest(), task in HEAD_TASKS)
            if not hint:
                return
            self.show(phase="wait", title="我在等你", hint=hint)
            self.pause(0.1)

    def copy(self):
        self.show(title="小熙在选题", hint="一共五轮，准备好跟我做")
        quiz, source = make_quiz(self.level, self.head, self.ai)
        self.check()
        self.show(source=source, scores=[])
        self.calibrate()
        scores = []
        used_praise = set()
        for number, tasks in enumerate(quiz, 1):
            self.show(round=number, progress=0, sequence=[POSES[t][0] for t in tasks])
            for index, task in enumerate(tasks, 1):
                self.wait_for_player(task)
                label, pose = POSES[task]
                self.show(phase="demo", step=index, title=label, hint="先看小熙做一次")
                self.drive(pose, head=self.head)
                self.pause(0.9)
                self.verify_arms()
                self.pause(1.05)
                if index < len(tasks):
                    self.drive(HOME, head=self.head)
                    self.pause(0.7)
            points = []
            for index, task in enumerate(tasks, 1):
                if len(tasks) > 1:
                    self.wait_for_player(task)
                    self.drive(POSES[task][1], head=self.head)
                self.show(step=index, pose=POSES[task][1])
                points.append(self.practice(task))
            self.drive(HOME, head=self.head)
            score = round(sum(points) / len(points))
            scores.append(score)
            stars = 3 if score >= 85 else 2 if score >= 62 else 1 if score >= 35 else 0
            self.show(phase="reward", title=praise_for_round(stars, used_praise, scores), stars=stars, progress=0,
                      scores=list(scores), hint="这一轮拿到 %d 分" % score)
            self.pause(2.1)
        average = round(sum(scores) / ROUNDS)
        return dict(phase="finish", title="五轮挑战完成！", average=average,
                    hint="平均 %d 分，给自己鼓鼓掌！" % average)
