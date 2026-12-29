#!/usr/bin/env bash
# 小熙 · 动作模仿 —— 启动脚本
#
# 用法：
#   export FAH_QWEN_API_KEY=sk-你的key
#   bash fah_run.sh                 # 正常启动
#   bash fah_run.sh --check         # 只自检
#   bash fah_run.sh --mock          # 假数据，先看页面
#   bash fah_run.sh --port 8091     # 换端口
#
# 也可以在同一个目录下放一个 .env 文件，内容一行：
#   FAH_QWEN_API_KEY=sk-你的key
# 这样就不用每次 export 了（.env 别提交、别外发）。

set -u
cd "$(dirname "$0")" || exit 1

if ! command -v python3 >/dev/null 2>&1; then
  echo "找不到 python3，先确认机器人上有 Python 3。"
  exit 1
fi

# ---------- 1. 取 API Key ----------
KEY="${FAH_QWEN_API_KEY:-${DASHSCOPE_API_KEY:-}}"

if [ -z "$KEY" ] && [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
  KEY="${FAH_QWEN_API_KEY:-${DASHSCOPE_API_KEY:-}}"
fi

# Windows 上编辑过的 .env 可能带 \r，去掉
KEY="${KEY%$'\r'}"

if [ -z "$KEY" ]; then
  echo "还没有设置 API Key。预设动作可以使用，模仿需要配置 FAH_QWEN_API_KEY。"
fi

case "$KEY" in
  ""|sk-*) ;;
  *) echo "提示：这个 key 不是 sk- 开头的，确认一下是不是填错了（继续启动）。" ;;
esac

# ---------- 2. 提醒自启服务 ----------
if command -v systemctl >/dev/null 2>&1; then
  if systemctl is-active --quiet tonypi.service 2>/dev/null; then
    echo "提示：tonypi.service 还在跑，会占着摄像头和串口。"
    echo "      先执行： sudo systemctl stop tonypi.service"
    echo ""
  fi
fi

# ---------- 3. 清掉上一次没退干净的实例 ----------
export FAH_QWEN_API_KEY="$KEY"
for arg in "$@"; do
  if [ "$arg" = "--check" ]; then
    exec python3 fah_main.py "$@"
  fi
done

if pgrep -f 'fah_main\.py' >/dev/null 2>&1; then
  echo "发现上一次的服务还在跑，先停掉它…"
  pkill -f 'fah_main\.py' 2>/dev/null
  sleep 2
fi

# ---------- 4. 启动 ----------
exec python3 fah_main.py "$@"
