"""Runs the worker's own pre-read check on files at and above the page and slide limits.

Usage, inside the backend container: python check_preflight.py FILE...
"""

import json
import sys

from app.ingestion.document_readers import InputLimitError, preflight_limits

for path in sys.argv[1:]:
    try:
        preflight_limits(path)
        print(json.dumps({"file": path.rsplit("/", 1)[-1], "refused": False}))
    except InputLimitError as error:
        print(json.dumps({"file": path.rsplit("/", 1)[-1], "refused": True, "reason": str(error)}, ensure_ascii=False))
