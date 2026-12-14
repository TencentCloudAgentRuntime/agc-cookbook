import json
import os
import sys
from pathlib import Path

if not __debug__:
    sys.exit("Unset PYTHONOPTIMIZE")
for k, v in json.loads(Path(".build/settings.json").read_text()).items():
    if os.environ.get(k) != v:
        sys.exit("Changed since step 1: " + k)
