"""Добавляет kezekshi/scripts в sys.path, чтобы модули пакета могли
делать `import run_scenario`, `import scenario` и т. д.

Импортировать первой строкой: `import _paths  # noqa: F401`.
"""
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "kezekshi" / "scripts"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
