from pathlib import Path
from shutil import copyfile
from textwrap import dedent
import re,sys,json
root=Path(__file__).resolve().parent.parent
dest=root/'小熙课程作业'/'小熙动作乐园'
base=dest/'04_核心源码'
src=root/'tonypi2025'/'Functions'
shared=base/'fah_imitate'
pi=base/'fah_imitate_robot'
for d in (shared/'web',pi,base/'model'):d.mkdir(parents=True,exist_ok=True)
def write(p,s,encode='utf-8'):
    p.write_text(s.strip()+'\n',encoding=encode,newline='\r\n' if p.suffix in ['.txt','.bat'] else '\n')
def copy(src,d):
    assert src.is_file() and not src.is_symlink()
    copyfile(src,d/src.name)
for name in ('fah_audio fah_camera fah_cloud fah_config fah_dialogue fah_game fah_main fah_moves fah_pose fah_qwen fah_robot fah_servo fah_voice fah_voice_setup fah_web test_fah_games test_fah_voice').split():
    copy(src/'fah_imitate'/(name+'.py'),shared)
copy(src/'fah_imitate'/'fah_wake.txt',shared)
for name in 'play.html play.js play.css voice.js boy.mp3 boy.json speech.json speech.mp3 xiaoxi.ico index.html app.js style.css'.split():
    copy(src/'fah_imitate'/'web'/name,shared/'web')
for name in 'pi_main.py preview.py viewer.py viewer.css viewer.js xiaoxi_check.bat xiaoxi_start.bat xiaoxi_status.bat xiaoxi_stop.bat xiaoxi_view.bat test_robot.py test_preview.py'.split():
    copy(src/'fah_imitate_robot'/name,pi)
for name in ['pose_landmarker_lite.task','face_landmarker.task']:
    copy(src/'model'/name,base/'model')
s=(src/'fah_imitate_robot'/'launch.py').read_text('utf-8')
conf='''
def settings():
    """课堂提交版。只从本机环境和新建的 robot.json 里读取配置。"""
    file = HERE / "robot.json"
    local = json.loads(file.read_text("utf-8-sig")) if file.exists() else {}
    host = (os.getenv("ROBOT_IP") or local.get("host", "")).strip()
    if not re.fullmatch(r"[A-Za-z0-9.-]+",host):
        raise SystemExit("请先照说明配置 robot.json 中的机器人地址。")
    os.environ["ROBOT_USER"] = os.getenv("ROBOT_USER") or local.get("user") or "pi"
    return host, os.environ.get("FAH_QWEN_API_KEY", "")

'''
s=s[:s.index('def settings():')]+conf+s[s.index('def run(client'):]
write(pi/'launch.py',s)
write(pi/'robot.example.json','{\n  "host": "",\n  "user": "pi"\n}')
write(pi/'.gitignore','robot.json\n__pycache__/\n*.log\n.env')
f=shared/'fah_main.py'
s=f.read_text("utf8").replace('电脑上直接双击 fah_start.bat，保持机器人原厂服务运行。','这是开发时的电脑入口。课堂展示用根目录 HTML，机身版入口见运行说明。').replace('请双击 fah_stop.bat','请在旧版窗口按 Ctrl+C').replace('请先双击 fah_stop.bat 关闭原来的窗口。','请先在旧版窗口按 Ctrl+C。')
write(f,s)
f=shared/'fah_game.py'
s=f.read_text('utf8').replace('请在电脑双击 fah_start.bat 连接 TonyPi','请按说明从 xiaoxi_start.bat 启动机身版')
write(f,s)
write(base/'run_tests.py','''"""只测试程序逻辑。不会连接机器人、调用云服务或启用相机。"""
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parent
for folder in ("fah_imitate", "fah_imitate_robot"):
    print(folder, flush=True)
    code = subprocess.call([sys.executable, "-B", "-X", "utf8", "-m", "unittest", "discover"],
                           cwd=root / folder)
    if code:
        raise SystemExit(code)
print("两组测试均已通过。")
''')
write(base/'check.bat','@echo off\nsetlocal\ncd /d "%~dp0"\nchcp 65001 >nul\npython -B -X utf8 run_tests.py\npause','ascii')
write(base/'requirements.txt','''# Desktop checks and SSH launcher. See the instructions for device dependencies.
numpy
Pillow
paramiko==5.1.0
''')
print('submission files',sum(p.is_file() for p in base.rglob('*')))
for file, old, new in [
    ('fah_main.py','先双击 fah_stop.bat 关闭原来的窗口。','请先在原窗口按 Ctrl+C。'),
    ('fah_voice_setup.py','双击 fah_voice_test.bat 在电脑上试玩。','机身版请按项目运行说明操作。')]:
    f=shared/file
    write(f,f.read_text("utf8").replace(old,new))
write(base/'prepare_voice.py','''"""下载并验证机身版需要的语音模型。已准备好的模型会直接复用。"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fah_imitate'))
from fah_voice_setup import prepare_models

if __name__ == '__main__':
    prepare_models()
    print('语音模型校验通过。请按运行说明配置自己的设备。')
''')
write(base/'评分示例.py','''"""离线演示中“双手举高”一题的分数来源，不连接机器人。"""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent / 'fah_imitate'))
from fah_moves import POSES, score_pose

if __name__ == '__main__':
    for name, angles in [('放下双手', POSES['rest'][1]), ('举左手', POSES['left'][1]),
                         ('双臂斜举', (110, 0, 110, 0)), ('双手举高', POSES['both'][1])]:
        print(name, score_pose('both', angles[:4], None), '分')
''')
copyfile(root/'.xiaoxi-course'/'validated'/'final.pptx',dest/'01_小熙动作乐园.pptx')
copyfile(root/'.xiaoxi-course'/'manual.pdf',dest/'03_项目说明与运行方法.pdf')
