"""只测试程序逻辑。不会连接机器人、调用云服务或启用相机。"""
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
