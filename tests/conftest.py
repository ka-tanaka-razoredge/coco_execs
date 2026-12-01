import sys
from pathlib import Path

# テストから coco_execs 直下のモジュール (coco, tools など) を import できるようにする
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
