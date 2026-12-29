"""两个游戏共用的动作、题目和评分规则。坐标取孩子面对屏幕时的左右。"""
from collections import deque
from contextlib import closing
import math
from pathlib import Path
import random
import sqlite3
from statistics import median

import fah_config as cfg
from fah_dialogue import BONUS
from fah_pose import Body, clamp

# (孩子左臂外展、屈肘、右臂外展、屈肘、向右看、向下看、左臂前摆、右臂前摆)
# 只有平面动作的题目可省略末尾两个前摆角。
HOME = (0, 0, 0, 0, 0, 0, 0, 0)
POSES = {
    "rest": ("放下双手", HOME),
    "left": ("举起左手", (153, 20, 0, 0, 0, 0)),
    "right": ("举起右手", (0, 0, 153, 20, 0, 0)),
    "both": ("双手举高", (153, 16, 153, 16, 0, 0)),
    "plane": ("双臂平举", (90, 0, 90, 0, 0, 0)),
    "reach": ("双臂前伸", (0, 0, 0, 0, 0, 0, 90, 90)),
    "left_side": ("左手平举", (90, 0, 0, 0, 0, 0)),
    "right_side": ("右手平举", (0, 0, 90, 0, 0, 0)),
    "look_left": ("向左看", (0, 0, 0, 0, -1, 0)),
    "look_right": ("向右看", (0, 0, 0, 0, 1, 0)),
    "down": ("低低头", (0, 0, 0, 0, 0, 1)),
    "up": ("抬抬头", (0, 0, 0, 0, 0, -1)),
    "center": ("头部回正", HOME),
}
HEAD_TASKS = ("look_left", "look_right", "down", "up")
ARM_TASKS = ("left", "right", "both", "plane", "left_side", "right_side")
RAISE_TASKS = ("left", "right", "both")
# 每档至少五句，同一局里不重复。显示和语音共用同一句。
PRAISE = (
    ("慢慢来，我陪你", "没关系，再试试", "别着急，看我做", "放轻松，接着来", "我们再来一次"),
    ("有点像啦", "快跟上啦", "对啦，继续加油", "再试一次就会啦", "坚持一下，加油"),
    ("做得不错呀", "这就对啦", "越来越像啦", "这次很稳哦", "跟得真好"),
    ("哇，学得好快呀", "跟我一模一样", "漂亮，三颗星", "给你点个赞", "太厉害啦", "小高手，就是你", "好耶，成功啦"),
)


def praise_for_round(stars, used, scores=()):
    # 用本局分数选有依据的鼓励，计分和播报都不需要等网络。
    special = None
    if len(scores) >= 3 and min(scores[-3:]) >= 85:
        special = BONUS[0]
    elif len(scores) >= 2:
        last = sum(scores[-2] >= x for x in (35, 62, 85))
        if stars == last + 1:
            special = BONUS[1]
        elif stars == 3 and last < 3:
            special = BONUS[2]
        elif scores[-1] >= scores[-2] + 16:
            special = BONUS[3]
    words = special if special and special not in used else random.choice([line for line in PRAISE[stars] if line not in used])
    used.add(words)
    return words


# 仅使用已核对过的原厂动作组。最后一列是这台机器的原厂文件总时长（秒）。
GAITS = {
    "turn_left": ("左转", "turn_left", 1.20),
    "turn_right": ("右转", "turn_right", 1.20),
    "forward": ("前进一步", "go_forward_one_step", 1.20),
    "back": ("快速后退一步", "back_fast", 1.00),
    "step": ("原地踏步", "stepping", 1.90),
}
# 后退时由原厂库衔接起步和收步，不对外开放这些内部动作。
BACK_TRANSITIONS = {
    "back_start": ("起步", "back_start", .50),
    "back_end": ("收步", "back_end", .40),
    "stand": ("站稳", "stand", .50),
}
TURNS = ("turn_left", "turn_right")
TURN_COUNTS = (1, 2, 3, 5)
DEFAULT_TURNS = 3
ROUNDS = 5


def load_gaits(action_dir):
    """只读本地动作帧估算每一步的占用时间，实际播放交给原厂 RunAction。"""
    groups = {**GAITS, **BACK_TRANSITIONS}
    if not action_dir:
        return groups
    for key, (label, name, seconds) in groups.items():
        path = Path(action_dir, name + ".d6a").resolve()
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.2)) as db:
                times = [row[0] for row in db.execute("SELECT Time FROM ActionGroup")]
        except sqlite3.Error:
            # 电脑上未拷贝该文件时，机器人仍可按名称播放。
            continue
        if times and all(type(ms) is int and ms > 0 for ms in times):
            # 电脑上的副本可能被剪短，不能比已知的真机时长更早下发下一组。
            groups[key] = (label, name, max(seconds, sum(times) / 1000))
    return groups


def arm_targets(values):
    """按原厂 pose_control.py 的 7/15 外展轴和步态文件的 8/16 前摆轴镜像。"""
    targets = {}
    for side, (elbow, roll, pitch, sign) in enumerate(((14, 15, 16, -1), (6, 7, 8, 1))):
        spread, bend = values[2*side:2*side+2]
        swing = values[6+side] if len(values) >= 8 else 0
        # 以站立 800/200 为起点，侧平举回到 500/500。再继续向上抬臂。
        opening = clamp((spread-8)/82, 0, 1)
        roll_delta = 300*opening + clamp(spread-90, 0, 70)*4
        # 前平举约 375 脉冲。后摆只留小行程，避免碰到躯干。
        travel = clamp((abs(swing)-9)*375/81, 0, 525 if swing >= 0 else 110)
        pitch_delta = travel if swing >= 0 else -travel
        # 侧平举时原厂直肘为 500。前伸时不把肩的动作叠加给肘部。
        flex = clamp((abs(bend)-15)*3.15, 0, 265)
        bend_delta = flex if bend >= 0 else -flex
        targets[roll] = round(500 + sign*(300-roll_delta))
        targets[pitch] = round(500 + sign*(225-pitch_delta))
        targets[elbow] = round(500 + sign*(75*(1-opening) + bend_delta))
    return targets


def head_targets(values):
    yaw, pitch = values[4:6]
    def target(center, extent, angle, limits):
        pulse = center + round(1.3 * extent * clamp(angle, -1, 1))
        return clamp(pulse, *limits)
    return {
        cfg.HEAD_PWM_PAN_ID: target(cfg.HEAD_PWM_PAN_CENTER, 220, yaw, cfg.HEAD_PWM_PAN_RANGE),
        cfg.HEAD_PWM_TILT_ID: target(cfg.HEAD_PWM_TILT_CENTER, 145, -pitch, cfg.HEAD_PWM_TILT_RANGE),
    }


def head_pose(face, base, yaw_reach=23):
    def axis(value, threshold, reach):
        weight = clamp((abs(value) - threshold) / (reach - threshold), 0, 1)
        return weight if value > 0 else -weight
    return [axis(face[0] - base[0], math.radians(4), math.radians(yaw_reach)),
            axis(face[1] - base[1], math.radians(3), math.radians(15))]


class HeadTracker:
    """连续两帧同向才起动。快速转头也保留，单帧跳点不驱动舵机。"""
    def __init__(self):
        self.samples = deque(maxlen=3)
        self.value = [0.0, 0.0]
        self.last = 0

    def update(self, face, base, stamp):
        if not face or base is None or stamp - self.last > 0.32:
            self.samples.clear()
        if not face or base is None or stamp <= self.last:
            return None
        self.last = stamp
        # 镜子中左右看约 18° 就能得到完整行程。保留正面死区，不改头部题的评分。
        self.samples.append(head_pose(face, base, yaw_reach=18))
        if len(self.samples) < 2:
            return None
        for i, axis in enumerate(zip(*self.samples)):
            before, current = axis[-2:]
            if max(abs(before), abs(current)) < .09:
                self.value[i] = 0.0
                continue
            if before * current <= 0:
                continue
            start = .18 if self.value[i]*current <= 0 else .09
            if min(abs(before), abs(current)) < start:
                continue
            target = median(axis)
            if abs(target-self.value[i]) >= .08:
                self.value[i] = target
        return self.value.copy()


def score_pose(task, arms, head, swing=(0, 0), heights=None):
    """满分允许儿童自然的角度差异。单手题还要看另一只手是否放下。"""
    goal = POSES[task][1]
    if task in HEAD_TASKS:
        if head is None:
            return None
        i = 0 if goal[4] else 1
        return round(100 * clamp(goal[4+i] * head[i] / 0.72, 0, 1))
    if arms is None:
        return None
    scores = []
    for i in (0, 2):
        target, angle = goal[i], arms[i]
        if task in RAISE_TASKS:
            # 外展和前摆是同一次抬臂的两个分量。斜举时要加回来。
            angle += max(0, swing[i//2])
        elif target != 90:
            angle = max(angle, swing[i//2])
        if target == 0:
            quality = ((90 if task in RAISE_TASKS else 80) - angle) / 54
        elif target == 90:
            quality = (62 - abs(angle - 90)) / 45
        else:
            quality = (angle - 85) / 28
            if heights and angle >= 50:
                # 小朋友常弯肘举手，手腕明显超过肩膀也算。高度用肩宽归一化。
                quality = max(quality, (heights[i//2] - .08) / .26)
        scores.append(clamp(quality, 0, 1))
    return round(100 * (0.7 * min(scores) + 0.3 * max(scores)))


def make_quiz(level, head, use_ai):
    allowed = ARM_TASKS + (HEAD_TASKS if head else ())
    if use_ai and cfg.QWEN_API_KEY:
        # 只请求题目编号。不得将孩子的画面、实时坐标或姓名交给出题模型。
        import fah_qwen as qwen
        try:
            prompt = ("为小学一二年级的模仿游戏编排5轮题目。每轮%d个不同动作，"
                      "难度逐步提升，至少用到4种动作。只能从 %s 中选。"
                      '只返回JSON对象，格式为 {"rounds":[["left"],...]}。'
                      % (level, ", ".join(allowed)))
            reply = qwen._http_post_json(
                cfg.QWEN_BASE_URL + "/chat/completions",
                {"model": cfg.QWEN_MODEL, "messages": [{"role": "user", "content": prompt}]},
                {"Content-Type": "application/json", "Authorization": "Bearer " + cfg.QWEN_API_KEY},
                timeout=5)
            message = qwen._text_of(reply["choices"][0]["message"])
            items = qwen._extract_json(message)["rounds"]
            if (isinstance(items, list) and len(items) == ROUNDS
                    and all(isinstance(row, list) and len(row) == level
                            and all(key in allowed for key in row) and len(set(row)) == level
                            for row in items)
                    and len({k for row in items for k in row}) >= 4):
                return items, "千问出题"
        except Exception:
            pass  # 接口不可用或格式非法时，本地出题仍能玩。
    # 每轮的首个动作都不同，第一次只做容易的手臂动作。
    first = random.choice(ARM_TASKS[:4])
    others = random.sample([key for key in allowed if key != first], ROUNDS - 1)
    quiz = [[k] + random.sample([t for t in allowed if t != k], level-1)
            for k in [first] + others]
    return quiz, "已改用本地出题" if use_ai else "本地出题"


def _body_median(samples):
    fields = []
    for column in zip(*samples):
        visible = [v for v in column if v is not None]
        fields.append(median(visible) if len(visible)*2 >= len(samples) else None)
    return Body(*fields)


class StepDetector:
    """肩线决定转向，画面中身体大小的相对变化决定远近。单次触发后须重新站稳。"""
    TURN = math.radians(13)
    HOLD = math.radians(10)
    RELEASE = math.radians(8)
    TURN_TIME = .24
    LABELS = {key: row[0] for key, row in GAITS.items()}

    def __init__(self):
        self.reset()

    def reset(self):
        self.base = None
        self.history = deque(maxlen=3)
        self.still = deque(maxlen=32)
        self.candidate = None
        self.since = self.last = 0
        self.rearming = False
        self.status = "请正对镜头站稳"
        self.angle = 0
        self.scale = None

    def _stand(self, body, stamp):
        # 动作结束后更新站立距离，但绝不把转过的肩膀当作新的正面。
        facing = self.base.yaw if self.base else 0
        if self.base:
            self.angle = round(math.degrees(body.yaw-facing))
            self._distance(body, abs(body.yaw-facing) > self.RELEASE)
        if abs(body.yaw-facing) > (self.RELEASE if self.base else math.radians(27)):
            self.still.clear()
            self.status = "请把双肩转回正面"
            return
        if (body.knees or 0) > .20:
            self.still.clear()
            self.status = "双脚站稳后继续"
            return
        if self.still:
            first = self.still[0][1]
            if (abs(body.yaw-first.yaw) > math.radians(10)
                    or any(a and b and abs(a/b-1) > .08
                           for a, b in ((body.span, first.span), (body.torso, first.torso)))):
                self.still.clear()
        self.still.append((stamp, body))
        self.status = "站稳一下，正在记录距离"
        while len(self.still) > 3 and stamp-self.still[1][0] >= .4:
            self.still.popleft()
        if len(self.still) < 3 or stamp-self.still[0][0] < .4:
            return
        baseline = _body_median([row for _, row in self.still])
        self.base = baseline._replace(yaw=facing) if self.base else baseline
        self.still.clear()
        self.rearming = False
        self.angle = 0
        self.scale = 0
        self.status = self._ready(body)

    def _ready(self, body):
        if body.torso is not None and self.base.torso is not None:
            return "已就绪，转肩或前后迈一步"
        if body.head_width and self.base.head_width:
            return "已就绪，只看到上半身，前后请迈大一点"
        return "可以转肩，前后走请让肩和髋入镜"

    def after_gait(self):
        self.rearming = True
        self.candidate = None
        self.still.clear()
        self.history.clear()
        self.last = 0
        self.status = "请把双肩转回正面，站稳后再走"

    def interrupted(self):
        """短暂遮挡丢弃触发计时，保留正面方向。长时间无帧由 update 重新校准。"""
        self.still.clear()
        self.history.clear()
        self.candidate = None
        self.status = "等待双肩入镜"

    def resume_after_disconnect(self):
        # 断线期间可能还在转肩，保留正面基准，避免回正被当成反方向转弯。
        if self.base is None:
            self.reset()
        else:
            self.after_gait()

    def _distance(self, body, turning):
        """至少两项一致才触发。脚踝可作佐证，不要求脚一定在画面里。"""
        def change(name):
            a, b = getattr(body, name), getattr(self.base, name)
            return a/b-1 if a and b else None

        torso, hips = change("torso"), change("hips")
        span = None if turning else change("span")
        sizes = [v for v in (torso, hips, span) if v is not None]
        feet = None
        if body.feet is not None and self.base.feet is not None:
            feet = body.feet-self.base.feet
        upper_only = torso is None and hips is None
        if upper_only and not turning and span is not None:
            width = change("head_width")
            if width is not None:
                sizes.append(width)
        self.scale = round(100*median(sizes)) if sizes else None
        if not sizes or max(abs(v) for v in sizes) > .65:
            return 0
        for direction in (1, -1):
            changes = [direction*v for v in sizes]
            # 半身入镜时要求更明显的靠近或远离，防止点头误触发。
            limit = .115 if upper_only else .065
            if (sum(v >= limit*.7 for v in changes) >= 2
                    and median(changes) >= limit):
                return direction
            if (feet is not None and direction*feet >= .018 and not upper_only
                    and max(changes) >= .055 and median(changes) > .025):
                return direction
        return 0

    def update(self, body, stamp):
        if not body:
            self.reset()
            return None
        if self.last and stamp <= self.last:
            return None
        if self.last and stamp - self.last > .38:
            self.reset()
        self.last = stamp
        body = Body(*body)
        if self.base is None or self.rearming:
            self._stand(body, stamp)
            return None

        self.history.append(body)
        current = _body_median(self.history)
        yaw = current.yaw - self.base.yaw
        self.angle = round(math.degrees(yaw))
        turn = "turn_right" if yaw > 0 else "turn_left"
        # 已明显转肩后允许几度抖动，靠近信号短暂波动也不能打断转肩计时。
        turning = abs(yaw) >= (self.HOLD if self.candidate == turn else self.TURN)
        distance = self._distance(current, abs(yaw) > self.RELEASE)
        intent = None
        if turning:
            intent = turn
        elif abs(yaw) > self.RELEASE:
            # 转肩时身体投影会变大。转完回正并重新站稳后才判断下一步。
            intent = None
        elif distance:
            intent = "forward" if distance > 0 else "back"
        elif (current.knees or 0) > .31:
            intent = "step"
        elif (abs(yaw) <= self.RELEASE and self.base.torso is None
              and current.torso is not None and not (self.base.head_width and current.head_width)):
            # 起初只有肩线，补齐髋部后需要一份新的距离基准。
            self.rearming = True
            self.candidate = None
            self._stand(current, stamp)
            return None

        if self.candidate != intent:
            self.candidate, self.since = intent, stamp
        if not intent:
            self.status = self._ready(current)
            if abs(yaw) > self.RELEASE:
                self.status = "再转一点，转到 %d° 后保持一下" % round(math.degrees(self.TURN))
            return None
        self.status = self.LABELS[intent] + "，保持一下"
        duration = self.TURN_TIME if turning else .34
        if current.torso is None and not turning:
            duration = .42
        if stamp-self.since < duration:
            return None
        self.after_gait()
        return intent
