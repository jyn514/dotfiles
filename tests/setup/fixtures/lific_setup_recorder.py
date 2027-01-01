import json
from pathlib import Path
import sys


print(json.dumps({"cwd": str(Path.cwd()), "args": sys.argv[1:]}))
if sys.argv[1:] == ["--migrate-from", "relative"]:
    print("fixture: expected an absolute source directory", file=sys.stderr)
    sys.exit(23)
