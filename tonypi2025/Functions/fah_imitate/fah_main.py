#!/usr/bin/env python3
# coding=utf8
"""
fah_main.py —— 入口

电脑上直接双击 fah_start.bat，保持机器人原厂服务运行。
    python fah_main.py --robot robot.local --pc-camera --open-browser

    python3 fah_main.py --port 8090                 # 换端口
    python3 fah_main.py --mock-camera --mock-servo  # 电脑上预览页面用
    python3 fah_main.py --mock                      # 全部假数据，纯调页面
    python3 fah_main.py --check                     # 只做一次自检，不启动服务
"""
import sys
import argparse
import re

import fah_config as cfg

# 用 nohup / 重定向跑的时候，print 不至于卡在缓冲区里
try:
    sys.stdout.reconfigure(line_buffering=True)
except Exception:
    pass


def parse_args():
    parser = argparse.ArgumentParser(description="小熙 · 看人模仿动作")
    parser.add_argument("--host", default=cfg.HOST, help="监听地址，默认 0.0.0.0")
    parser.add_argument("--port", type=int, default=cfg.PORT, help="监听端口，默认 %d" % cfg.PORT)
    parser.add_argument("--mock-camera", action="store_true", help="用程序生成的假画面")
    parser.add_argument("--mock-qwen", action="store_true", help="不调用模型，返回固定动作")
    parser.add_argument("--mock-servo", action="store_true", help="不驱动舵机，只打印")
    parser.add_argument("--mock", action="store_true", help="上面三个全部打开")
    parser.add_argument("--robot", help="通过局域网连接 TonyPi 原厂接口，填写机器人的 IP 或主机名")
    parser.add_argument("--pc-camera", action="store_true", help="连接真机时使用电脑摄像头")
    parser.add_argument("--voice-test", action="store_true", help="仅使用电脑麦克风和音箱进行对话试玩")
    parser.add_argument("--open-browser", action="store_true", help="网页服务启动后打开浏览器")
    parser.add_argument("--check", action="store_true", help="只自检，然后退出")
    args = parser.parse_args()
    if args.voice_test:
        if args.robot or args.pc_camera or args.check:
            parser.error("本机语音试玩不能指定机器人、启用摄像头或进行硬件自检")
        args.host = "127.0.0.1"
        args.mock = True
    if args.robot and (not re.fullmatch(r"[A-Za-z0-9.-]+", args.robot) or
                       args.mock or args.mock_servo or args.mock_camera or args.mock_qwen or args.check):
        parser.error("--robot 需要一个有效的主机名或 IPv4 地址，且不能与模拟或自检选项同时使用")
    if args.pc_camera and not args.robot:
        parser.error("--pc-camera 需要与 --robot 一起使用")
    if args.robot and args.host == cfg.HOST:
        args.host = "127.0.0.1"
    return args


def check():
    import fah_servo
    import fah_camera

    print("=" * 56)
    print("配置自检")
    print("=" * 56)
    print("模型      : %s" % (cfg.QWEN_MODEL if not cfg.MOCK_QWEN else "MOCK"))
    print("接口地址  : %s/chat/completions" % cfg.QWEN_BASE_URL)
    key = cfg.QWEN_API_KEY or ""
    masked = (key[:6] + "****" + key[-4:]) if len(key) > 12 else ("未填写" if not key else "太短")
    print("API Key   : %s" % masked)
    print("动作组目录: %s" % (fah_servo.find_action_dir() or "没找到！"))
    print("OpenCV    : %s" % ("有" if fah_camera.HAS_CV2 else "没有"))
    print("Pillow    : %s" % ("有" if fah_camera.HAS_PIL else "没有"))
    print("腿部动作  : %s" % ("开" if cfg.LEGS_ENABLED else "关（推荐）"))
    print("头部动作  : %s" % cfg.HEAD_MODE)
    print("")

    cam = fah_camera.CameraSource()
    ok = cam.wait_ready(6.0)
    print("摄像头    : %s" % ("出图正常" if ok else "6 秒内没有画面{}".format("（MOCK）" if cam.mock else "")))
    cam.close()

    drv = fah_servo.ServoDriver()
    print("舵机      : %s" % ("MOCK（不驱动）" if drv.mock else "已连接"))
    if drv.action_dir:
        try:
            frames = drv.play_action("stand")
            print("站立动作  : %d 帧执行完毕" % frames)
        except Exception as exc:
            print("站立动作  : 失败 %s" % exc)
    print("")


def port_free(host, port):
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def reopen_local(args):
    if not args.open_browser or args.host != "127.0.0.1":
        return False
    import json
    import urllib.request
    import webbrowser
    url = "http://127.0.0.1:%d/" % args.port
    try:
        http = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with http.open(url + "api/local", timeout=1) as response:
            details = json.load(response)
        if (details.get("app") == "fah-imitate" and details.get("robot") == args.robot
                and bool(details.get("voice_test")) == args.voice_test
                and details.get("mock") == args.mock_servo
                and details.get("pc_camera") == (not args.voice_test and (args.pc_camera or not args.robot))):
            webbrowser.open(url)
            return True
    except (OSError, ValueError, AttributeError):
        pass
    return False


def main():
    args = parse_args()

    if args.check:
        check()
        return 0

    if args.mock:
        args.mock_camera = args.mock_qwen = args.mock_servo = True

    # 先看端口，免得摄像头和串口都打开了才失败
    if not port_free(args.host, args.port):
        if reopen_local(args):
            return 0
        print("")
        print("  [x] 端口 %d 已经被占用了，多半是上一次的服务还没退干净。" % args.port)
        if args.voice_test:
            print("      请在原来的语音试玩窗口中按 Ctrl+C。")
        else:
            print("      如需重启本地游戏，先双击 fah_stop.bat 关闭原来的窗口。")
        print("")
        return 1

    import fah_web
    robot = None
    if args.robot:
        from fah_robot import TonyPiRPC
        robot = TonyPiRPC(args.robot)
        if not args.pc_camera:
            cfg.MIRROR = False

    app = fah_web.FahApp(
        mock_camera=args.mock_camera or None,
        mock_qwen=args.mock_qwen or None,
        mock_servo=args.mock_servo or None,
        robot=robot,
        pc_camera=args.pc_camera,
    )
    if args.voice_test or (robot and args.pc_camera and args.host == "127.0.0.1"):
        from fah_voice import VoiceHub
        if args.voice_test:
            app.camera.close()  # 试玩连模拟画面也不需要持续生成
            app.pc_camera = False
        app.voice = VoiceHub(app, test=args.voice_test)
    try:
        fah_web.serve(app, host=args.host, port=args.port, open_browser=args.open_browser)
    except OSError as exc:
        if "Address already in use" in str(exc) or getattr(exc, "errno", None) == 98:
            print("端口 %d 被占用了，先 pkill -f fah_imitate/fah_main.py 再试。" % args.port)
        else:
            raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
