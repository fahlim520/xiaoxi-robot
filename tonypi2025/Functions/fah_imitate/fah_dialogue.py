"""小熙的离线对话。识别结果只能选择游戏和选项，不能拼装舵机或系统指令。"""
from dataclasses import dataclass
import re
import time


MENU = "我在！魔法镜子，你做我学。跟我学，我做你学。还可以说，聊聊天！"
GREETINGS = (MENU, "嘿，我是小熙！玩魔法镜子，跟我学，还是聊聊天呀？",
             "到！今天想玩魔法镜子，跟我学，还是先聊聊天？")
CHAT = "好呀，我最爱聊天啦！别说姓名和住址哦。你想聊什么？"
CHAT_FAIL = "哎呀，我刚才走神啦！再问我一次，或者说换个游戏吧。"
CHAT_PRIVATE = "这个小秘密，留给自己吧！你喜欢什么小动物呀？"
CHAT_LOCAL = "先来玩游戏吧！魔法镜子，还是跟我学？"
CHAT_CARE = "这件事可以告诉身边信任的大人，请他陪你一起想办法。"
BONUS = ("连着三次满星啦！", "又多了一颗星！", "这回拿到满星啦！", "这次进步好大呀！")
MIRROR = "好呀，玩魔法镜子！只动手，还是加上转头？也可以说一起走路。"
COPY = "那就跟我学吧！每轮学几个动作？可以选一个、两个或三个。"
ARM = "好，我只学你的手臂。准备好了吗？"
HEAD = "好，我跟着你动手、转头。准备好了吗？"
WALK = "要一起走路啦。请大人确认周围有空地，再说确认走路。"
LEVELS = ("一轮一个动作，准备好了吗？", "一轮两个动作，准备好了吗？", "一轮三个动作，准备好了吗？")
COPY_HEAD = "加上头部动作啦，准备好了吗？"
WAIT = "好，等你准备好再说开始。"
ASK = "没听清呢，可以说魔法镜子，或者跟我学。"
CHECK = "准备好了就说开始，也可以说换个游戏。"
PAUSE = "先休息一下吧。想重新开始，就说继续。"
STOP = "好，停下来啦。下次再叫我吧！"
NO_CAMERA = "还没看到摄像头，等画面恢复后再说开始吧。"
FAILED = "这次没能开始，请看看屏幕上的提示。"
TEST_MIRROR = "开始跟随！现在是语音试玩，可以说暂停、换个游戏，或者结束。"
TEST_COPY = "轮到我示范啦！现在是语音试玩，听完可以说下一题，或者换个游戏。"
TEST_MORE = "听好下一题。"
AGAIN = "还想玩吗？可以说再来一局，或者换个游戏。"
PROMPTS = (*GREETINGS, CHAT, CHAT_FAIL, CHAT_PRIVATE, CHAT_LOCAL, CHAT_CARE, *BONUS,
           MIRROR, COPY, ARM, HEAD, WALK, *LEVELS, COPY_HEAD, WAIT, ASK,
           CHECK, PAUSE, STOP, NO_CAMERA, FAILED, TEST_MIRROR, TEST_COPY, TEST_MORE, AGAIN)

# 短唤醒词在中文转写中常被写成同音字。只允许出现在称呼开头。
WAKE = re.compile(r"^(?:你好|嗨|嘿|哈喽|喂|hi|hello)?(?:[小晓筱][熙西溪希夕曦惜汐兮晰锡习喜席嘻昔息犀熹茜吸细悉系c]|[孝笑校][息溪西熙]){1,2}")
HALT = re.compile(r"^(?:请|帮我|给我|快|赶快|赶紧|先|马上|立刻|可以|我想|我要|我们|好了)*"
                  r"(?:停止|停下|停一停|停一下|停住|别动|不要动|不玩|不要玩|退出|结束|拜拜|再见|取消|关掉|关闭|停$|停停)")
PAUSED = re.compile(r"^(?:请|先|我想|我要|我们)?(?:暂停|休息|歇一|等一等|等一下)")
CHANGE = re.compile(r"换(?:一?个|种|一下|游戏|模式|别的)|重新选|返回|回到菜单|有哪些|有什么游戏|怎么玩")
WANT_CHAT = re.compile(r"^(?:我|我们|咱们|想|要|来|一起|和你|跟你|先|请|陪我|进入|打开|选)*"
                       r"(?:聊聊|聊聊天|聊天|聊会天|聊一会儿天|聊一聊|说说话|聊个天|陪我聊天)(?:模式)?[啊吧呀啦]*$")
NO = re.compile(r"不[要行想用玩是走]|别走|不$|没准备|没好|还没|等会|不可以|不行|不跟|不动|别开始|不开始")
YES = re.compile(r"^(?:我|我们|小熙|现在|已经|那就|那|好|好的|可以|行|嗯|来|请|都)*"
                 r"(?:准备好(?:了|啦)?|开始(?:游戏|挑战|跟随)?|可以开始|继续(?:游戏)?|再来一局|再玩一次|好了|好|好的|行|可以|对)"
                 r"(?:吧|呀|啊|啦|了|哦|咯|喽|呢|嘛)*$")


def normalize(text):
    return re.sub(r"[^0-9a-z\u3400-\u9fff]", "", text.lower()).translate(
        str.maketrans("準備鏡學頭個兩簡單轉動換遊戲結束暫開關選擇隨難點舉雙臂隻還",
                      "准备镜学头个两简单转动换游戏结束暂开关选择随难点举双臂只还"))


def mode_for(s):
    if re.search(r"你(?:来)?(?:跟着?我|模仿我|学我)|我(?:来|想|要)?(?:当老师|先做|做你学)|让你(?:学|模仿)|镜子|魔法|模仿我|跟随|第[一1][个格]|^[一1]$", s):
        return "mirror"
    if re.search(r"我(?:来|想|要|想要)?(?:跟着?你|学你|模仿你)|跟我学|^我学$|你(?:来)?(?:当老师|先做|做我学|教我|出题)|打分|拿星|第[二2][个格]|^[二2]$", s):
        return "copy"


@dataclass
class Reply:
    words: str = ""
    start: dict = None
    stop: bool = False
    next_question: bool = False
    chat_text: str = ""


class Dialogue:
    def __init__(self):
        self.reset()

    def reset(self):
        self.stage = "sleep"
        self.mode = ""
        self.head = self.walk = False
        self.level = 1
        self.deadline = 0

    def enter(self, stage, words="", **kw):
        self.stage = stage
        self.deadline = time.monotonic() + 45 if stage not in ("sleep", "playing") else 0
        return Reply(words, **kw)

    def expired(self):
        return bool(self.deadline and time.monotonic() >= self.deadline)

    def question(self):
        if self.mode == "copy":
            return LEVELS[self.level-1]
        return WALK if self.walk else HEAD if self.head else ARM

    def options(self):
        return dict(mode=self.mode, head=self.head, walk=self.mode == "mirror" and self.walk,
                    level=self.level, ai=False, back_steps=1)

    def pick(self, mode):
        self.reset()
        self.mode = mode
        return self.enter("setup", MIRROR if mode == "mirror" else COPY)

    def answer(self, text, *, interrupt_only=False):
        if self.expired():
            self.reset()
        s = normalize(text)
        wake = WAKE.match(s)
        if wake:
            s = s[wake.end():]
        active = self.stage == "playing"
        if self.stage == "sleep" and not wake:
            return None
        # 「小熙，停止」有时会被连写为「消息停止」。仅在游戏中作为停止口令。
        chatting = self.stage == "chat"
        if (active or chatting) and re.fullmatch(r"消息(?:停止|停下|结束游戏|别动)", s):
            s = s[2:]
        if chatting and re.fullmatch(r"(?:我|先|我们)?(?:不想聊|不聊|别聊|停止聊天|结束聊天|退出聊天)(?:了|啦|吧)?", s):
            s = "停止"
        # 避免扬声器读出「换个游戏」「确认走路」等提示时给自己下指令。
        if interrupt_only and not ((active or self.stage == "chat") and re.fullmatch(
                r"(?:请|快|赶快|马上)?(?:暂停|停|停止|停止游戏|停下|停下来|别动|不要动|结束游戏)", s)):
            return None
        if HALT.search(s) or (active and re.search(r"(?:停止|停下|结束游戏|别动)$", s)):
            self.reset()
            return Reply(STOP, stop=True)
        if PAUSED.search(s) and self.stage == "chat":
            self.reset()
            return Reply(STOP, stop=True)
        if PAUSED.search(s) and self.mode:
            return self.enter("paused", PAUSE, stop=True)
        if (CHANGE.search(s) and not (chatting and "话题" in s)) or (wake and not s.strip("呀啊呢在吗你好")):
            self.reset()
            return self.enter("choose", MENU, stop=active)
        if WANT_CHAT.fullmatch(s) and (not active or wake):
            self.reset()
            return self.enter("chat", CHAT, stop=active)
        if self.stage == "chat":
            # 只允许明确的游戏名称切回选项，聊天内容绝不能跳过游戏确认。
            change = re.fullmatch(r"(?:我|我们|想|要|来|换成|开始|一起|玩|选|就)*"
                                  r"(魔法镜子|跟我学)(?:游戏|模式)?[吧呀啦]*", s)
            if change:
                return self.pick("mirror" if change[1] == "魔法镜子" else "copy")
            if not s:
                return None
            return self.enter("chat", chat_text=s)
        if active:
            if self.mode == "copy" and re.search(r"下一题|下一个|再出一题", s):
                return Reply(TEST_MORE, next_question=True)
            if not wake:
                return None
            self.reset()
            return self.enter("choose", MENU, stop=True)
        if self.stage in ("sleep", "choose"):
            choice = mode_for(s) if not NO.search(s) else None
            if choice:
                return self.pick(choice)
            return self.enter("choose", MENU if wake else ASK)

        if self.stage in ("paused", "again") and YES.fullmatch(s):
            return self.enter("confirm", self.question())
        if self.stage in ("paused", "again"):
            choice = mode_for(s) if not NO.search(s) else None
            return self.pick(choice) if choice else self.enter("choose", MENU)

        if self.mode == "mirror":
            no_walk = re.search(r"不.{0,3}(?:走|动腿|行走)|别走|原地|只动|不用|不要|不需要|不想", s)
            arm_only = re.search(r"只.{0,3}(?:手|胳膊|手臂)|不.{0,3}(?:头|转头)|手臂|胳膊|举手|动手", s)
            head = re.search(r"头|脑袋", s) and not re.search(r"不.{0,3}头|别.{0,2}头", s)
            if self.stage == "confirm" and self.walk and re.fullmatch(r"(?:我|大人|已经)?确认走路(?:了|吧)?", s):
                return self.enter("playing", start=self.options())
            walking = re.search(r"走路|行走|转身|转弯|迈步|前进|后退", s)
            if no_walk or arm_only or head or walking:
                self.walk = bool(walking and not no_walk and not NO.search(s))
                self.head = bool(head)
                return self.enter("confirm", self.question())
        else:
            if re.search(r"头|脑袋", s):
                self.head = not bool(re.search(r"不.{0,3}头|别.{0,2}头", s))
            count = re.search(r"简单|容易|普通|中等|困难|挑战难度|[一二两三123](?!下|会|点|起)", s)
            if count and not NO.search(s):
                self.level = 3 if count[0] in ("三","3","困难","挑战难度") else 2 if count[0] in ("二","两","2","普通","中等") else 1
                return self.enter("confirm", self.question())
            if self.head and "头" in s:
                return self.enter("confirm", COPY_HEAD)
        if self.stage == "setup":
            if YES.fullmatch(s) or NO.search(s):
                return self.enter("confirm", self.question())
            return self.enter("setup", MIRROR if self.mode == "mirror" else COPY)
        if self.walk:
            return self.enter("confirm", WALK)
        if NO.search(s):
            return self.enter("confirm", WAIT)
        if YES.fullmatch(s):
            return self.enter("playing", start=self.options())
        return self.enter("confirm", CHECK)
