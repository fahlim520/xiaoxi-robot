# -*- coding: utf-8 -*-
"""Windows 端访问 TonyPi 自带的 JSON-RPC 接口。"""
import json
import http.client
import urllib.error
import urllib.request


class RobotConnectionError(RuntimeError):
    """没有收到有效回包。此时动作有可能已经执行，不能重发原来的动作。"""


class TonyPiRPC:
    def __init__(self, address):
        self.address = address
        self.url = "http://%s:9030/" % address
        self.camera_url = "http://%s:8080/?action=snapshot" % address
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.error = ""

    def call(self, method, args, timeout=3):
        message = {"jsonrpc": "2.0", "method": method, "params": args, "id": 1}
        request = urllib.request.Request(
            self.url, json.dumps(message).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with self.opener.open(request, timeout=timeout) as response:
                reply = json.load(response)
            if reply.get("id") != 1 or "result" not in reply:
                raise ValueError("TonyPi 未返回有效的 %s 结果" % method)
            self.error = ""
            return reply["result"]
        except (urllib.error.HTTPError, ValueError, AttributeError) as exc:
            self.error = "TonyPi 接口 %s 返回异常：%s" % (method, exc)
            raise RuntimeError(self.error) from exc
        except (OSError, http.client.HTTPException) as exc:
            self.error = "TonyPi %s:9030 的 %s 通信中断：%s" % (self.address, method, exc)
            raise RobotConnectionError(self.error) from exc

    def status(self):
        try:
            if self.call("echo", ["fah"], timeout=1.0) != "fah":
                self.error = "9030 端口未返回 TonyPi 的探测响应"
        except RuntimeError:
            pass
        return self.error

    def _command(self, method, args):
        # 实时写入只等一次短回包。读全身 15 个关节的诊断操作保留较长超时。
        result = (self.call(method, args, timeout=0.85)
                  if method in ("SetBusServoPulse", "set_pwm_servo", "RunAction")
                  else self.call(method, args))
        if isinstance(result, list) and len(result) >= 2 and result[0] is True:
            return result[1]
        self.error = "机器人返回 %s 失败：%s" % (method, result)
        raise RuntimeError(self.error)

    def bus_servo_set_position(self, duration, positions):
        # 标准版原厂 RPC 接受 1–16 号四肢舵机。
        params = [int(round(duration * 1000)), len(positions)]
        for sid, pulse in positions:
            params.extend((sid, pulse))
        self._command("SetBusServoPulse", params)

    def pwm_servo_set_position(self, duration, positions):
        params = [int(round(duration * 1000)), len(positions)]
        for sid, pulse in positions:
            params.extend((sid, pulse))
        self._command("set_pwm_servo", params)

    def play_once(self, action):
        self._command("RunAction", [action, 1])

    def joint_positions(self):
        pulses = self._command("GetBusServosPulse", ["angularReadback"])
        if not isinstance(pulses, list) or not pulses or not all(
            type(value) is int and 0 <= value <= 1000 for value in pulses
        ):
            raise RuntimeError("原厂接口未返回有效的舵机位置")
        return dict(enumerate(pulses, 1))
