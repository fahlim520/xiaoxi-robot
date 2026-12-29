#!/usr/bin/env python3
# coding=utf8
"""
fah_selftest.py —— 不接摄像头、不联网，单独验证舵机

先在机器人上跑这个，确认「站得住、胳膊能动、头会转」：
    python3 fah_selftest.py
    python3 fah_selftest.py --mock     # 电脑上跑，只打印不动
    python3 fah_selftest.py --head     # 单独确认头部是总线 17/18 还是 PWM 1/2
"""
import time
import argparse

import fah_config as cfg
from fah_servo import ServoDriver, ROLES


def show(drv, degrees, note):
    pulses = drv.pulses_from_degrees(degrees)
    safe = drv.apply(pulses)
    print("  %-12s %s" % (note, " ".join(
        "%d(%s)=%d" % (sid, ROLES.get(sid, "?"), safe[sid])
        for sid in sorted(safe) if abs(degrees.get(sid, 0)) > 0)))
    time.sleep(cfg.MOVE_TIME_MS / 1000.0 + 0.3)


def head_test(drv):
    # 不管配置里写的是什么，这里强行按总线舵机发，好让人看清到底是哪种头
    cfg.HEAD_MODE = "bus"
    print("先动总线舵机 17/18（如果头动了，HEAD_MODE 用 \"bus\"）")
    for sid, val, name in ((17, 620, "头往左"), (17, 420, "头往右"), (17, 500, "回正"),
                           (18, 400, "低头"), (18, 560, "抬头"), (18, 500, "回正")):
        print("  %s -> %d 号 = %d" % (name, sid, val))
        drv.apply({17: drv.current.get(17, 500), 18: drv.current.get(18, 500), sid: val})
        time.sleep(0.9)

    if drv.ctl is None:
        print("没有串口，跳过 PWM 测试")
        return

    print("再动 PWM 舵机 1/2（如果这次头动了，HEAD_MODE 用 \"pwm\"）")
    for sid, us, name in ((1, 1800, "PWM1 转"), (2, 1800, "PWM2 转")):
        print("  %s -> %d 号 = %dus" % (name, sid, us))
        try:
            drv.ctl.set_pwm_servo_pulse(sid, us, 600)
        except Exception as exc:
            print("    失败：%s" % exc)
        time.sleep(1.0)
    try:
        drv.ctl.set_pwm_servo_pulse(1, cfg.HEAD_PWM_PAN_CENTER, 600)
        drv.ctl.set_pwm_servo_pulse(2, cfg.HEAD_PWM_TILT_CENTER, 600)
    except Exception:
        pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mock", action="store_true", help="只打印，不驱动舵机")
    parser.add_argument("--head", action="store_true", help="只测头部（确认是总线还是 PWM）")
    args = parser.parse_args()

    drv = ServoDriver(mock=args.mock or None)
    print("舵机模式 : %s" % ("MOCK" if drv.mock else "真实硬件"))
    print("动作组   : %s" % drv.action_dir)
    print("")

    if args.head:
        drv.stand()
        head_test(drv)
        drv.stand()
        return

    print("[1/6] 站立")
    drv.stand()
    time.sleep(0.7)

    print("[2/6] 抬右臂")
    show(drv, {16: 70, 14: 30, 15: -20}, "右臂抬起")

    print("[3/6] 抬左臂")
    show(drv, {8: 70, 6: 30, 7: -20}, "左臂抬起")

    print("[4/6] 双臂上举")
    show(drv, {8: 88, 6: 35, 16: 88, 14: 35}, "双臂上举")

    print("[5/6] 微微屈膝")
    show(drv, {2: 25, 10: 25, 3: 15, 11: 15}, "屈膝下蹲")

    print("[6/6] 转头低头")
    show(drv, {17: 30, 18: 25}, "头转一下")

    print("回站立位")
    drv.stand()
    drv.close()
    print("完成。某个关节没动、方向反了或者幅度太大，就改 fah_config.SERVO_TABLE 里那一行。")


if __name__ == "__main__":
    main()
