"""Load the local models and previously rendered lines as a new manual-audio project."""

import os
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))

if __name__ == "__main__":
    from backend.app.services.demo import demo
    from backend.app.store import Store

    project = demo(Store(os.environ.get("GGYY_DATA_DIR") or root / "data"))
    print(f"{project.title} · {len(project.lines)} 句 · {project.id}")
