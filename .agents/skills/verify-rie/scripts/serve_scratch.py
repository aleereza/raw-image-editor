#!/usr/bin/env python3
"""Start `rie serve` for a verification run, serving the run's own web build (verification scaffolding).

Not run by hand: `rie_verify.py up` and `restart` start it with the checkout's Python, PYTHONPATH=<checkout>/src and
RIE_VERIFY_WEB_DIST set: `serve_scratch.py --config CONFIG serve --port PORT`. The app serves <checkout>/web/dist,
which in the main checkout belongs to the owner's always-on server; this launcher points it at the run's build and
otherwise runs `rie` unchanged. The first line it prints names the code it loaded, which `rie_verify.py doctor`
checks.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# The analysis pool's workers import this module again as their main module: only the server may run below.
if __name__ == "__main__":
    if "RIE_VERIFY_WEB_DIST" not in os.environ:
        sys.exit("serve_scratch.py: `rie_verify.py up` (or `restart`) starts this launcher; run that instead")
    import rie
    from rie import cli
    from rie.api import app as api_app

    api_app.WEB_DIST = Path(os.environ["RIE_VERIFY_WEB_DIST"])
    print(f"rie-verify: rie from {Path(rie.__file__).resolve().parent}; web from {api_app.WEB_DIST}", flush=True)
    sys.exit(cli.main(sys.argv[1:]))
