"""Package the API for Azure App Service (zip deploy).

Same contents as the Docker image: the API code, the read-only Gold snapshot, and the docs the
assistant searches. App Service installs requirements.txt (a copy of requirements-api.txt).

    python backend/make_api_zip.py api.zip
"""

import sys
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ITEMS = [
    ("backend/requirements-api.txt", "requirements.txt"),
    ("backend/src", None),
    ("backend/data/warehouse.duckdb", None),
    ("README.md", None),
    ("docs", None),
    ("fabric/README.md", None),
    ("fabric/warehouse", None),
]


def main(out: Path) -> None:
    if not (REPO / "backend/data/warehouse.duckdb").exists():
        sys.exit("backend/data/warehouse.duckdb is missing: run the refresh first (python -m ingest.cli).")
    n = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for src, dest in ITEMS:
            p = REPO / src
            files = [p] if p.is_file() else [f for f in p.rglob("*") if f.is_file() and "__pycache__" not in f.parts]
            for f in files:
                z.write(f, dest if dest and p.is_file() else f.relative_to(REPO).as_posix())
                n += 1
    print(f"{out}: {n} files, {out.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "api.zip"))
