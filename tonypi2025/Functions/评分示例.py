"""离线演示中“双手举高”一题的分数来源，不连接机器人。"""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent / 'fah_imitate'))
from fah_moves import POSES, score_pose

if __name__ == '__main__':
    for name, angles in [('放下双手', POSES['rest'][1]), ('举左手', POSES['left'][1]),
                         ('双臂斜举', (110, 0, 110, 0)), ('双手举高', POSES['both'][1])]:
        print(name, score_pose('both', angles[:4], None), '分')
