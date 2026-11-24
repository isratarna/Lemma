"""Lemma evaluation harness (PLAN.md section 5). Run with the api venv: ``python -m eval.run``.

The harness imports the backend (``app.*``) directly, so the ``api/`` directory is put on the
import path here. Run it from the repository root.
"""

import sys
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
API_DIR = REPO_DIR / "api"

if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))
