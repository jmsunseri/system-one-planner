from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # plugin root, so `system_one_planner` imports as a package
    sys.path.insert(0, str(ROOT))
