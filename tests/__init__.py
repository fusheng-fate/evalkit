"""测试包。"""

import sys
from pathlib import Path

# 保证 `python -m pytest` 从任意目录跑都能 import evalkit
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
