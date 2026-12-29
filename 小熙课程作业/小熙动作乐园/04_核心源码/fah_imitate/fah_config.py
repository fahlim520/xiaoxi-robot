# -*- coding: utf-8 -*-
"""
fah_config.py —— 小熙「看人模仿动作」功能的全部配置

改这里就够了，不用动其它文件。
"""
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


# ============================================================
# 一、HTTP 服务
# ============================================================
HOST = "0.0.0.0"
PORT = 8090          # 浏览器访问 http://<机器人IP>:8090

# 点了按钮之后等多久才截图（毫秒）。留 2 秒，人来得及把动作摆好。
CAPTURE_DELAY_MS = 2000


# ============================================================
# 二、摄像头
# ============================================================
CAMERA_INDEX = -1     # -1 表示让 OpenCV 自动挑（TonyPi 一般用 -1 或 0）
CAMERA_WIDTH = 640
CAMERA_HEIGHT = 480
CAMERA_FPS = 30
MIRROR = True         # 画面左右镜像，看着更像照镜子
JPEG_QUALITY = 80
CAPTURE_DIR = os.path.join(BASE_DIR, "captures")


# ============================================================
# 三、Qwen 多模态大模型
# ============================================================
# API Key 只从环境变量读，不写进代码（免得打包发给别人时把 key 带出去）。
#   export FAH_QWEN_API_KEY=sk-xxx
# 也认阿里云官方常用的 DASHSCOPE_API_KEY，两个填一个就行。
QWEN_API_KEY = (os.environ.get("FAH_QWEN_API_KEY")
                or os.environ.get("DASHSCOPE_API_KEY")
                or "").strip()
QWEN_BASE_URL = os.environ.get("FAH_QWEN_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1").rstrip("/")
# 模型名。已实测：本账号下 qwen4-max 可以读图；qwen-vl-max / qwen-vl-max-latest
# 在这个账号里不存在（会报 404 Model not exist）。
# 备选（也能读图）：qwen3-vl-plus
# 想临时换： export FAH_QWEN_MODEL=qwen3-vl-plus
QWEN_MODEL = os.environ.get("FAH_QWEN_MODEL", "qwen4-max")
QWEN_TIMEOUT = 45
QWEN_MAX_SIDE = 768   # 送给模型的图片最长边
QWEN_RETRY = 1


# ============================================================
# 四、舵机
# ============================================================
ACTION_DIR_CANDIDATES = [
    "/home/pi/TonyPi/ActionGroups",
    os.path.join(BASE_DIR, "..", "..", "ActionGroups"),
    os.path.join(BASE_DIR, "..", "ActionGroups"),
]

# ------------------------------------------------------------------
# 舵机表（根据 ActionGroups 里的实际动作反推出来的）
#
# 编号规律（官方结构）：
#   1~4   左腿：踝、膝、髋前后、髋左右
#   6~8   左臂：肘、肩外展、肩前后
#   9~12  右腿：踝、膝、髋前后、髋左右
#   14~16 右臂：肘、肩外展、肩前后
#   17    头左右
#   18    头上下
#
# sign：正角度时脉冲往哪边走（+1 变大 / -1 变小）
# positive：这个关节「正角度」对应什么动作，直接写进 prompt 给模型看
# ------------------------------------------------------------------
SERVO_TABLE = [
    {"id": 1,  "name": "左脚踝",     "neutral": 500, "lo": 400, "hi": 600, "kind": "leg",  "sign": +1, "positive": "脚尖下压"},
    {"id": 2,  "name": "左膝",       "neutral": 390, "lo": 150, "hi": 650, "kind": "leg",  "sign": -1, "positive": "屈膝"},
    {"id": 3,  "name": "左髋前后",   "neutral": 500, "lo": 200, "hi": 800, "kind": "leg",  "sign": +1, "positive": "大腿前抬"},
    {"id": 4,  "name": "左髋左右",   "neutral": 600, "lo": 450, "hi": 750, "kind": "leg",  "sign": +1, "positive": "大腿外展"},
    {"id": 5,  "name": "左腕",       "neutral": 500, "lo": 380, "hi": 620, "kind": "arm",  "sign": +1, "positive": "手腕内收"},
    {"id": 6,  "name": "左肘",       "neutral": 575, "lo": 200, "hi": 930, "kind": "arm",  "sign": +1, "positive": "屈肘"},
    {"id": 7,  "name": "左肩外展",   "neutral": 800, "lo": 500, "hi": 950, "kind": "arm",  "sign": -1, "positive": "左臂向身体侧面张开"},
    {"id": 8,  "name": "左肩前后",   "neutral": 725, "lo": 120, "hi": 950, "kind": "arm",  "sign": -1, "positive": "左臂向前抬起"},
    {"id": 9,  "name": "右脚踝",     "neutral": 500, "lo": 400, "hi": 600, "kind": "leg",  "sign": -1, "positive": "脚尖下压"},
    {"id": 10, "name": "右膝",       "neutral": 610, "lo": 350, "hi": 850, "kind": "leg",  "sign": +1, "positive": "屈膝"},
    {"id": 11, "name": "右髋前后",   "neutral": 500, "lo": 200, "hi": 800, "kind": "leg",  "sign": -1, "positive": "大腿前抬"},
    {"id": 12, "name": "右髋左右",   "neutral": 400, "lo": 250, "hi": 550, "kind": "leg",  "sign": -1, "positive": "大腿外展"},
    {"id": 13, "name": "右腕",       "neutral": 500, "lo": 380, "hi": 620, "kind": "arm",  "sign": -1, "positive": "手腕内收"},
    {"id": 14, "name": "右肘",       "neutral": 425, "lo": 70,  "hi": 800, "kind": "arm",  "sign": -1, "positive": "屈肘"},
    {"id": 15, "name": "右肩外展",   "neutral": 200, "lo": 50,  "hi": 500, "kind": "arm",  "sign": +1, "positive": "右臂向身体侧面张开"},
    {"id": 16, "name": "右肩前后",   "neutral": 275, "lo": 50,  "hi": 880, "kind": "arm",  "sign": +1, "positive": "右臂向前抬起"},
    {"id": 17, "name": "头左右",     "neutral": 500, "lo": 320, "hi": 760, "kind": "head", "sign": +1, "positive": "向左转头"},
    {"id": 18, "name": "头上下",     "neutral": 500, "lo": 250, "hi": 620, "kind": "head", "sign": -1, "positive": "低头"},
]

# 站立基准位（stand.d6a 第一帧；全给 500 机器人会蹲下去）
STAND_POSE = {row["id"]: row["neutral"] for row in SERVO_TABLE}

# 各部分最大转动角度（±度），角度按 90° 满量程折算成该舵机的可用行程。
# 腿别给太大，机器人没有平衡控制，腿动多了会站不稳。
ARM_MAX_DEG = 90
LEG_MAX_DEG = 60
HEAD_MAX_DEG = 45

# 额头外的开关
LEGS_ENABLED = True          # 腿也参与（默认开；想更稳就改 False）
HEAD_MODE = "none"           # 旧版单次模仿关闭头部。小游戏有独立的头部开关。

# PWM 头部舵机，单位微秒。小游戏另有更小的最大偏移量。
HEAD_PWM_PAN_ID = 2
HEAD_PWM_TILT_ID = 1
HEAD_PWM_PAN_CENTER = 1500
HEAD_PWM_TILT_CENTER = 1500
HEAD_PWM_PAN_RANGE = (1200, 1800)
HEAD_PWM_TILT_RANGE = (1250, 1750)

# 动作时间
MOVE_TIME_MS = 900           # 从当前姿势平滑转到目标姿势
AUTO_STAND_MS = 8000         # 模仿完保持多久自动回站立位；0 = 不回


# ------------------------------------------------------------------
# 预设动作：action 播放官方动作组，frames 选取起止帧（从 1 开始，含两端）。
# degrees 按舵机编号设置角度，含义见 SERVO_TABLE 的「正」列。
# 想加动作就往这个列表里加一条，重启服务即可。
# ------------------------------------------------------------------
PRESETS = [
    {"name": "stand",     "label": "站直"},
    {"name": "left_arm",  "label": "抬左手",   "action": "left_hand"},
    {"name": "right_arm", "label": "抬右手",   "action": "right_hand"},
    {"name": "both_arms", "label": "双手上举", "degrees": {8: 60, 6: 25, 16: 60, 14: 25}},
    {"name": "left_leg",  "label": "抬左腿",   "action": "stepping", "frames": (1, 2)},
    {"name": "right_leg", "label": "抬右腿",   "action": "stepping", "frames": (3, 4)},
    {"name": "head_down", "label": "低着头",   "degrees": {18: 35}},
    {"name": "wave",      "label": "举手打招呼", "action": "wave"},
]


# ============================================================
# 五、调试
# ============================================================
MOCK_SERVO = False       # True：只打印，不驱动舵机
MOCK_CAMERA = False      # True：用假画面
MOCK_QWEN = False        # True：不调用模型，返回固定动作
