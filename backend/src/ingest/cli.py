"""Run the local medallion ETL from the command line.

    cd backend
    .venv/Scripts/python -m ingest.cli                 # all steps
    .venv/Scripts/python -m ingest.cli silver gold     # selected steps

Run from backend/src (or with PYTHONPATH=src). While the API is running, prefer the
'local_refresh' job so the API swaps the new gold file in without a restart.
"""

from __future__ import annotations

import logging
import os
import sys
import time

from ingest.local_etl import STEPS, Paths
from settings import get_settings


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    s = get_settings()
    steps = argv or list(STEPS)
    unknown = [x for x in steps if x not in STEPS]
    if unknown:
        print(f"unknown steps {unknown}; choose from {list(STEPS)}", file=sys.stderr)
        return 2
    for name in steps:
        t0 = time.time()
        print(f"== {name}", flush=True)
        result = STEPS[name](s, lambda m: print("   " + m, flush=True))
        if name == "gold":
            os.replace(result, Paths(s.local_data_dir).gold)
        print(f"   done in {time.time() - t0:.0f}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
