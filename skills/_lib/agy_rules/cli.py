"""Entry point install.ps1 and uninstall.ps1 run by path: `cli.py sync|check|remove [--home DIR]` (see rules.py)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agy_rules.rules import main

sys.exit(main())
