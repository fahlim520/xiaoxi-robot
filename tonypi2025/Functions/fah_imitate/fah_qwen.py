# -*- coding: utf-8 -*-
"""
fah_qwen.py —— 把「当前帧」交给 Qwen 视觉大模型，让它给出各关节的角度

只依赖标准库 urllib，树莓派上不用额外 pip 装东西。

为什么给角度而不是直接给脉宽：
  模型对「抬手 60 度」的把握比对「脉宽 320」准得多；
  角度怎么换算成脉宽、限在哪，由 fah_servo 精确控制，人也方便调。
"""
import json
import base64
import time
import urllib.error
import urllib.request

import fah_config as cfg


class FahModelError(Exception):
    """模型调用/解析失败。"""


# ------------------------------------------------------------
# Prompt
# ------------------------------------------------------------
def build_prompt():
    lines = []
    lines.append("你是一个人形机器人动作模仿引擎，运行在 TonyPi 18 自由度人形机器人上。")
    lines.append("图里有一个完整的人。请把他这一瞬间的姿势，换算成机器人各关节的转动角度。")
    lines.append("")
    lines.append("关节表（编号 | 部位 | 正角度的含义 | 角度范围）：")
    for row in cfg.SERVO_TABLE:
        kind = row["kind"]
        limit = {"arm": cfg.ARM_MAX_DEG, "leg": cfg.LEG_MAX_DEG, "head": cfg.HEAD_MAX_DEG}[kind]
        lines.append("%2d | %s | 正=%s | -%d~%d" % (row["id"], row["name"], row["positive"], limit, limit))
    lines.append("")
    lines.append("说明：")
    lines.append("- 角度 0 表示站立不动时的自然姿势；正数按上表，负数表示相反方向。")
    lines.append("- 机器人正面对着人，按镜面方式模仿：人的真实右臂对应机器人左臂（5~8 号），真实左臂对应机器人右臂（13~16 号），腿同理。")
    if cfg.MIRROR:
        lines.append("- 输入图像已经水平翻转。人正对镜头时，画面右侧是人的真实右侧。")
    else:
        lines.append("- 人正对镜头时，画面左侧是人的真实右侧。")
    lines.append("- 向两侧平举用7和15号，约90度。朝镜头前伸用8和16号，约55度。注意这两组肩关节方向不同。")
    lines.append("- 前伸时手腕和肘部可能在照片中重叠，手臂伸直时6和14号屈肘均给0。")
    lines.append("- 腿最多 %d 度。抬腿、屈膝这类动作要给足角度（45~60 度），给太小机器人做出来看不出来。" % cfg.LEG_MAX_DEG)
    lines.append("  抬腿时：抬起的那条腿，髋（前后）和膝都给 45~60 度；另一条腿给 0，当作支撑腿。")
    lines.append("  不要两条腿同时离地。")
    lines.append("- 头部最多 %d 度，跟着人脸的朝向转就行。" % cfg.HEAD_MAX_DEG)
    lines.append("")
    lines.append("输出要求：只输出一个 JSON 对象，不要解释、不要 markdown 代码块。格式：")
    lines.append('{"action_name":"动作名","description":"一句话描述这个人的动作","confidence":0.9,"joints":{' +
                 ",".join('"%d":0' % row["id"] for row in cfg.SERVO_TABLE) + "}}")
    lines.append("")
    lines.append("规则：")
    lines.append("- joints 必须包含 1~18 全部编号，数值为整数（度）；")
    lines.append("- 每个值都必须落在上表范围内，拿不准就给 0；")
    lines.append("- 动作要能稳稳站着做出来，不要设计跳跃、倒地、劈叉这类动作；")
    lines.append('- 看不见的关节给 0。画面里没有人或看不清任何姿势时，只输出 {"error":"no_person"}。')
    return "\n".join(lines)


# ------------------------------------------------------------
# 调用
# ------------------------------------------------------------
def _http_post_json(url, payload, headers, timeout):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:400]
        except Exception:
            pass
        raise FahModelError("模型接口返回 %s：%s" % (exc.code, detail or exc.reason))
    except urllib.error.URLError as exc:
        raise FahModelError("连不上模型接口（%s），检查机器人能不能上网、地址对不对" % exc.reason)
    except Exception as exc:
        raise FahModelError("请求模型失败：%s" % exc)

    try:
        return json.loads(raw)
    except ValueError:
        raise FahModelError("模型接口返回的不是 JSON：%s" % raw[:200])


def _text_of(message):
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                parts.append(item.get("text") or "")
            elif isinstance(item, str):
                parts.append(item)
        return "".join(parts)
    return ""


def _extract_json(text):
    """模型偶尔会裹一层 ```json ... ``` 或者多说两句，这里尽量把 JSON 抠出来。"""
    text = (text or "").strip()
    if not text:
        raise FahModelError("模型返回了空内容")

    if text.startswith("```"):
        lines = [ln for ln in text.splitlines() if not ln.strip().startswith("```")]
        text = "\n".join(lines).strip()

    try:
        return json.loads(text)
    except ValueError:
        pass

    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        chunk = text[start:end + 1]
        try:
            return json.loads(chunk)
        except ValueError:
            import re
            chunk2 = re.sub(r",\s*([}\]])", r"\1", chunk)
            try:
                return json.loads(chunk2)
            except ValueError:
                pass
    raise FahModelError("模型返回的内容里找不到 JSON：%s" % text[:200])


def _to_int_map(raw):
    out = {}
    valid_ids = {row["id"] for row in cfg.SERVO_TABLE}
    for key, value in raw.items():
        try:
            sid = int(str(key).lower().replace("id", "").replace("servo", "").replace("关节", "").strip())
            if sid in valid_ids and not isinstance(value, bool):
                out[sid] = int(round(float(value)))
        except (TypeError, ValueError, OverflowError):
            continue
    return out


def _normalize(obj):
    if not isinstance(obj, dict):
        raise FahModelError("模型返回的 JSON 不是对象")
    if obj.get("error"):
        raise FahModelError("画面里看不清人的动作，请调整距离或光线再试一次")

    degrees = obj.get("joints") or obj.get("angles") or obj.get("degrees")
    pulses = obj.get("servos") or obj.get("pulses")

    result = {
        "action_name": str(obj.get("action_name") or obj.get("action") or "未知动作")[:24],
        "description": str(obj.get("description") or "")[:200],
        "raw": json.dumps(obj, ensure_ascii=False),
    }
    try:
        result["confidence"] = max(0.0, min(1.0, float(obj.get("confidence", 0.0))))
    except (TypeError, ValueError):
        result["confidence"] = 0.0

    for field, values in (("degrees", degrees), ("targets", pulses)):
        if isinstance(values, dict):
            joints = _to_int_map(values)
            if joints:
                result[field] = joints
                return result
    raise FahModelError("模型没有返回有效的关节数据")


def mock_result():
    """不联网时的假结果：假装看到一个人双手举过头顶，方便先验证整条链路。"""
    degrees = {row["id"]: 0 for row in cfg.SERVO_TABLE}
    degrees.update({8: 88, 6: 35, 16: 88, 14: 35, 17: 0, 18: -8})
    return {
        "action_name": "双手高举",
        "description": "（MOCK）画面里的人把两只手都举过了头顶",
        "confidence": 0.99,
        "degrees": degrees,
        "raw": json.dumps({"mock": True, "joints": degrees}, ensure_ascii=False),
        "mock": True,
    }


def analyze(jpeg_bytes, mock=None):
    """主入口：一张 JPEG → 动作结果 dict（degrees 或 targets）。"""
    mock = cfg.MOCK_QWEN if mock is None else bool(mock)
    if mock:
        time.sleep(0.6)
        return mock_result()

    if not jpeg_bytes:
        raise FahModelError("没有可送分析的画面")

    key = (cfg.QWEN_API_KEY or "").strip()
    if not key:
        raise FahModelError("还没有配置 API Key：先 export FAH_QWEN_API_KEY=sk-你的key 再启动")
    if any(ord(ch) > 127 for ch in key):
        raise FahModelError("API Key 里有中文/全角字符，检查是不是填错了")

    b64 = base64.b64encode(jpeg_bytes).decode("ascii")
    payload = {
        "model": cfg.QWEN_MODEL,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64}},
                {"type": "text", "text": build_prompt()},
            ],
        }],
        "temperature": 0.2,
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": "Bearer " + key,
    }
    url = cfg.QWEN_BASE_URL + "/chat/completions"

    last_error = None
    for attempt in range(cfg.QWEN_RETRY + 1):
        try:
            data = _http_post_json(url, payload, headers, cfg.QWEN_TIMEOUT)
            choices = data.get("choices") or []
            if not choices:
                raise FahModelError("模型没有返回 choices：%s" % json.dumps(data, ensure_ascii=False)[:200])
            text = _text_of(choices[0].get("message") or {})
            return _normalize(_extract_json(text))
        except FahModelError as exc:
            last_error = exc
            if attempt < cfg.QWEN_RETRY:
                time.sleep(1.0)
    raise last_error


if __name__ == "__main__":
    print(build_prompt())
