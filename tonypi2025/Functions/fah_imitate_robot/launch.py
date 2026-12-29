"""电脑仅做启动器，向已信任的 TonyPi 装载一份临时运行包。"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shlex
import sys
import tarfile
import time
import urllib.request

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "fah_imitate"
sys.path.insert(0, str(SOURCE))
from fah_audio import CACHE, KWS, RobotOutput
from fah_voice_setup import FILES, PARTS, valid

UNIT = "xiaoxi-robot.service"
REMOTE = "/home/pi/.cache/xiaoxi-pi"
RUNTIME = REMOTE + "/onnx-2.0.4"
ASSETS = REMOTE + "/models"
ENV = "OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MPLBACKEND=Agg PYTHONPATH=" + RUNTIME
MODULES = ("fah_audio.py", "fah_dialogue.py", "fah_config.py", "fah_camera.py",
           "fah_cloud.py", "fah_game.py", "fah_moves.py", "fah_pose.py",
           "fah_robot.py", "fah_voice.py", "fah_wake.txt")



def settings():
    """课堂提交版。只从本机环境和新建的 robot.json 里读取配置。"""
    file = HERE / "robot.json"
    local = json.loads(file.read_text("utf-8-sig")) if file.exists() else {}
    host = (os.getenv("ROBOT_IP") or local.get("host", "")).strip()
    if not re.fullmatch(r"[A-Za-z0-9.-]+",host):
        raise SystemExit("请先照说明配置 robot.json 中的机器人地址。")
    os.environ["ROBOT_USER"] = os.getenv("ROBOT_USER") or local.get("user") or "pi"
    return host, os.environ.get("FAH_QWEN_API_KEY", "")

def run(client, command, data=b"", timeout=20, check=True):
    channel = client.get_transport().open_session(timeout=6)
    try:
        channel.settimeout(timeout)
        channel.set_combine_stderr(True)
        channel.exec_command(command)
        if data:
            channel.sendall(data)
        channel.shutdown_write()
        answer = channel.makefile("rb").read().decode("utf8", errors="replace").strip()
        if channel.recv_exit_status() != 0 and check:
            raise RuntimeError(answer[-500:] or "机器人未完成请求")
        return answer
    finally:
        channel.close()


def prepare(client):
    print("正在检查机器人端的语音识别环境…", flush=True)
    code = "import sherpa_onnx as so; assert so.__version__ == '2.0.4'"
    test = ENV + " python3 -B -c " + shlex.quote(code)
    run(client, f"umask 077; mkdir -p {ASSETS}/{KWS} && "
        f"({test} 2>/dev/null || python3 -B -m pip install -q --disable-pip-version-check "
        f"--no-cache-dir --timeout 50 --retries 1 --index-url https://pypi.org/simple "
        f"--only-binary=:all: --target {RUNTIME} sherpa-onnx==2.0.4) && {test}", timeout=300)
    files = {name: (CACHE / name, digest) for name, (_, digest) in FILES.items()}
    files.update({KWS + "/" + name: (CACHE / KWS / name, digest) for name, digest in PARTS.items()})
    for name in ("pose_landmarker_lite.task", "face_landmarker.task"):
        path = HERE.parent / "model" / name
        files[name] = (path, hashlib.sha256(path.read_bytes()).hexdigest())
    with client.open_sftp() as sftp:
        for name, (path, digest) in files.items():
            remote = ASSETS + "/" + name
            try:
                if sftp.stat(remote).st_size == path.stat().st_size:
                    if run(client, "sha256sum " + remote).split()[0] == digest:
                        continue
            except FileNotFoundError:
                pass
            if not valid(path, digest):
                raise RuntimeError("请先在电脑运行原项目的 fah_voice_setup.py，缺少 " + name)
            print("正在准备", name, "(%.1f MB)" % (path.stat().st_size / 1e6), flush=True)
            part = remote + ".part"
            current = 0
            try:
                current = sftp.stat(part).st_size
            except FileNotFoundError:
                pass
            if current >= path.stat().st_size:
                current = 0
            with path.open("rb") as src, sftp.open(part, "r+" if current else "wb") as target:
                target.set_pipelined(True)
                target.seek(current)
                src.seek(current)
                next_report = current + 50_000_000
                while True:
                    chunk = src.read(32768)
                    if not chunk:
                        break
                    target.write(chunk)
                    current += len(chunk)
                    if current >= next_report:
                        print("已经发送 %d MB" % (current / 1e6), flush=True)
                        next_report += 50_000_000
            if run(client, "sha256sum " + part, timeout=45).split()[0] != digest:
                raise RuntimeError("机器人上的模型校验失败 " + name)
            sftp.posix_rename(part, remote)
    print("机器人语音和视觉模型已校验。", flush=True)


def package():
    """按白名单构建临时运行包，不递归打包项目目录。"""
    payload = io.BytesIO()
    with tarfile.open(fileobj=payload, mode="w:gz", compresslevel=1) as archive:
        onboard = ("pi_main.py", "preview.py")
        for name in (*MODULES, "web/boy.json", "web/boy.mp3", *onboard):
            path = (HERE if name in onboard else SOURCE) / name
            if path.is_symlink() or not path.is_file():
                raise ValueError("缺少运行文件 " + name)
            if name.endswith(".py") and re.search(rb"sk-[A-Za-z0-9._-]{18,}", path.read_bytes()):
                raise ValueError("检测到疑似长期密钥，已停止打包 " + name)
            archive.add(path, arcname=name, recursive=False)
    return payload.getvalue()


def temporary(key, seconds=1800):
    if not key:
        return {}
    url = "https://dashscope.aliyuncs.com/api/v1/tokens?expire_in_seconds=%d" % seconds
    req = urllib.request.Request(url, data=b"", headers={"Authorization": "Bearer " + key})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as resp:
            result = json.load(resp)
        token = result["token"]
        if token.startswith("st-") and token != key:
            return {"ticket": token, "expires": int(result["expires_at"])}
    except Exception as exc:
        print("临时聊天凭证暂不可用，仍能玩游戏。", type(exc).__name__)
    return {}


CONTROL = """
import os, socket, sys
with socket.socket(socket.AF_UNIX) as sock:
    sock.settimeout(4)
    sock.connect(os.environ['XDG_RUNTIME_DIR']+'/xiaoxi-robot/control.sock')
    sock.sendall(sys.stdin.buffer.read())
    sock.shutdown(socket.SHUT_WR)
    sys.stdout.buffer.write(sock.recv(16384))
"""


def query(client, ticket=None):
    request = dict(action="refresh" if ticket else "status", **(ticket or {}))
    result = run(client, "python3 -B -c " + shlex.quote(CONTROL),
                 (json.dumps(request)+"\n").encode(), timeout=8)
    return json.loads(result)


def active(client):
    return run(client, "systemctl --user is-active " + UNIT, check=False) in ("active", "activating")


def boot(client):
    # systemd 在用户私有 tmpfs 创建目录，退出、失败或关机时清除本次程序和音频。
    wait = ('cd "$RUNTIME_DIRECTORY" || exit 1; '
            'for n in $(seq 1 300); do if test -f ready; then '
            'exec /usr/bin/python3 -B -u pi_main.py; fi; sleep .2; done; exit 1')
    options = ("--property=RuntimeDirectory=xiaoxi-robot --property=RuntimeDirectoryMode=0700 "
               "--property=UMask=0077 --property=LimitCORE=0 --property=TimeoutStopSec=15 "
               "--property=StandardOutput=null --property=StandardError=null ")
    cmd = ("systemd-run --user --quiet --collect --unit=" + UNIT + " " + options +
           "/usr/bin/env " + ENV + " FAH_VOICE_DIR=" + ASSETS + " /bin/sh -c " + shlex.quote(wait))
    data = package()
    run(client, cmd)
    try:
        run(client, 'umask 077; cd "$XDG_RUNTIME_DIR/xiaoxi-robot" && tar xzf - && touch ready',
            data, timeout=50)
    except Exception:
        run(client, "systemctl --user stop " + UNIT, check=False)
        raise


def wait_ready(client, ticket):
    deadline = time.monotonic() + 40
    latest = {}
    while time.monotonic() < deadline:
        if not active(client):
            raise RuntimeError("机身程序已退出，请运行 launch.py check 检查设备。")
        try:
            latest = query(client, ticket)
            ticket = {}
            if latest["ready"] and latest["fps"]:
                return latest
        except (RuntimeError, ValueError):
            pass
        time.sleep(.6)
    if not latest:
        raise RuntimeError("机身服务未能就绪，请检查机器人后重试。")
    return latest


def close_pc(host):
    """仅关闭与真机冲突的空闲旧入口，先检查挂载地址和游戏状态。"""
    http = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for port in (8090, 8091):
        url = "http://127.0.0.1:%d/api/" % port
        try:
            with http.open(url+"local", timeout=.55) as resp:
                local = json.load(resp)
        except (OSError, ValueError):
            continue
        if local.get("app") != "fah-imitate":
            continue
        if not local.get("voice_test") and local.get("robot") != host:
            continue
        if local.get("voice_test") and not local.get("mic_ready"):
            continue
        if not local.get("voice_test"):
            with http.open(url+"game/state", timeout=2) as resp:
                if json.load(resp)["game"].get("active"):
                    raise RuntimeError("电脑版正在做动作，请先在原页面点停止。")
        request = urllib.request.Request(url+"local/stop", data=b"", headers={"X-Fah-Local": "stop"})
        with http.open(request, timeout=4) as resp:
            if not json.load(resp)["ok"]:
                raise RuntimeError("请先关闭电脑版。")
        print("已释放电脑上的旧会话。")


def show(status):
    print("机身版%s，已运行 %d 秒。" % ("已就绪" if status["ready"] else "正在等待设备", status["uptime"]))
    print("摄像头识别 %d 帧/秒，画面中 %d 人，麦克风%s，机器人控制%s。" %
          (status["fps"], status["people"], "就绪" if status["mic"] else "未就绪",
           "正常" if status["connected"] else "未连接"))
    print("语音状态 %s，当前游戏 %s。已发送 %d 组指令。" %
          (status["stage"], status["mode"] or "无", status["commands"]))
    if status["error"]:
        print(status["error"])
    if status["cloud"]:
        print("聊天授权还剩约 %d 分钟，再次双击可续期。" % ((status["cloud"]+59)//60))
    else:
        print("聊天未授权。两个动作游戏不依赖聊天授权。")


def diagnose(client):
    # 独立临时目录，测试完成即自动回收。
    check = """
import io, os, subprocess, sys, tarfile, tempfile
with tempfile.TemporaryDirectory(dir=os.environ['XDG_RUNTIME_DIR']) as d:
    with tarfile.open(fileobj=io.BytesIO(sys.stdin.buffer.read()), mode='r:gz') as src:
        for item in src:
            if not item.isfile() or '..' in item.name or item.name.startswith('/'):
                raise ValueError('unexpected file')
            src.extract(item, path=d)
    sys.exit(subprocess.call([sys.executable, '-B', '-c', 'import pi_main; pi_main.diagnose()'], cwd=d))
"""
    result = run(client, ENV + " FAH_VOICE_DIR=" + ASSETS + " python3 -B -c " + shlex.quote(check),
                 package(), timeout=60)
    print(result.splitlines()[-1])


def main():
    parser = argparse.ArgumentParser(description="小熙机器人独立版")
    parser.add_argument("task", choices=["start", "stop", "status", "check", "restart"],
                        nargs="?", default="start")
    task = parser.parse_args().task
    host, key = settings()
    print("正在连接 TonyPi", host, flush=True)
    link = RobotOutput(host)
    try:
        client = link.connect()
        client.get_transport().set_keepalive(7)
        running = active(client)
        if task == "stop":
            if running:
                run(client, "systemctl --user stop " + UNIT)
            if active(client):
                raise RuntimeError("机身版仍在退出，请稍后查状态。")
            print("机身版已关闭，原厂服务继续运行。")
            return 0
        if task == "status" or (task == "check" and running):
            if running:
                show(query(client))
            else:
                print("机身版没有运行。")
            return 0
        if running and task == "restart":
            if query(client)["active"]:
                raise RuntimeError("先对小熙说停止，再重新启动。")
            run(client, "systemctl --user stop " + UNIT)
            running = False
        if not running:
            prepare(client)
            if task == "check":
                diagnose(client)
                return 0
        close_pc(host)
        if not running:
            print("正在装载机身版，请让小熙站稳，手臂和脚下留出空地。", flush=True)
            boot(client)
        state = wait_ready(client, temporary(key))
        show(state)
        if not state["ready"]:
            return 1
        print("可以关闭电脑了。请对机器人说「你好，小熙」。")
        print("说「停止」结束一局。叫醒后说「关闭程序」可退出机身版。")
        return 0
    except Exception as exc:
        detail = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        for value in (key, os.environ.get("ROBOT_PASS")):
            if value:
                detail = detail.replace(value, "***")
        print("启动器提示", detail)
        print("请检查机器人开机状态、IP、SSH 和原厂服务。")
        return 1
    finally:
        link.close()


if __name__ == "__main__":
    sys.exit(main())
