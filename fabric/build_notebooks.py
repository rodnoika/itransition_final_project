"""Convert the percent-format notebook sources (fabric/notebooks/*.py) into .ipynb files
that Fabric can import (Workspace > Import > Notebook > From this computer).

    python fabric/build_notebooks.py        # writes fabric/notebooks/dist/*.ipynb
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "notebooks"
DIST = SRC / "dist"
CELL = re.compile(r"^# %%(?P<md> \[markdown\])?(?P<rest>.*)$")


def convert(path: Path) -> dict:
    cells: list[dict] = []
    current: dict | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        m = CELL.match(line)
        if m:
            current = {"cell_type": "markdown" if m["md"] else "code", "metadata": {}, "source": []}
            if 'tags=["parameters"]' in m["rest"]:
                current["metadata"] = {"tags": ["parameters"]}   # Fabric parameter cell
            cells.append(current)
            continue
        if current is None:
            continue
        if current["cell_type"] == "markdown":
            line = line[2:] if line.startswith("# ") else line.lstrip("#")
        current["source"].append(line + "\n")
    for c in cells:
        while c["source"] and not c["source"][-1].strip():
            c["source"].pop()
        if c["source"]:
            c["source"][-1] = c["source"][-1].rstrip("\n")
        if c["cell_type"] == "code":
            c.update(execution_count=None, outputs=[])
    return {
        "cells": cells,
        "metadata": {
            "kernel_info": {"name": "synapse_pyspark"},
            "kernelspec": {"name": "synapse_pyspark", "display_name": "Synapse PySpark", "language": "Python"},
            "language_info": {"name": "python"},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }


def main() -> int:
    DIST.mkdir(exist_ok=True)
    for src in sorted(SRC.glob("nb_*.py")):
        out = DIST / (src.stem + ".ipynb")
        out.write_text(json.dumps(convert(src), indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"{src.name} -> {out.relative_to(HERE.parent)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
