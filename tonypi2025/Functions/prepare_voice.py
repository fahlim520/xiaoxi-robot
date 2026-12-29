"""下载并验证机身版需要的语音模型。已准备好的模型会直接复用。"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fah_imitate'))
from fah_voice_setup import prepare_models

if __name__ == '__main__':
    prepare_models()
    print('语音模型校验通过。请按运行说明配置自己的设备。')
