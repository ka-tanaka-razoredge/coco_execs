import sys
from pathlib import Path

# テストから coco_execs 直下のモジュール (coco, tools など) を import できるようにする
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest


@pytest.fixture(autouse=True)
def _disable_knowledge_first(monkeypatch):
    """/ask の「先ず knowledge を読む」段は既定で切る。

    既存のテストは call_llm の呼び出し順をモックで決めているので、段が増えると順がずれる。
    この段を試すテストは coco.KNOWLEDGE_FIRST_ENABLED を True に戻す (test_knowledge_first.py)。
    """
    import coco

    monkeypatch.setattr(coco, "KNOWLEDGE_FIRST_ENABLED", False)
