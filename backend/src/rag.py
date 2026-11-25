"""Retrieval over the project's own documentation (README, data dictionary, Fabric guide, Gold DDL).

The corpus is small (about a hundred sections), so a pure-Python BM25 index built at startup is
enough: no embedding model, no API cost, no network. The assistant calls `search` with an English
query (the docs are in English); the model translates the user's question itself.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parents[2]

# Files the assistant may cite, relative to the repository root.
DOC_FILES = (
    "README.md",
    "docs/data-dictionary.md",
    "fabric/README.md",
    "fabric/warehouse/01_create_gold.sql",
)

MAX_CHUNK_CHARS = 1800
STOPWORDS = frozenset(
    "a an and are as at be by for from has have how i in is it its of on or that the this to was were "
    "what when where which who why will with does do can".split()
)


@dataclass(frozen=True)
class Chunk:
    source: str  # repo-relative path
    heading: str
    text: str


def _tokens(text: str) -> list[str]:
    out = []
    for t in re.findall(r"[a-z0-9]+(?:\.[0-9]+)?", text.lower()):
        if t in STOPWORDS or len(t) < 2:
            continue
        # Light stemming so "trips"/"trip" and "zones"/"zone" match.
        if len(t) > 4 and t.endswith("ies"):
            t = t[:-3] + "y"
        elif len(t) > 3 and t.endswith("s") and not t.endswith("ss"):
            t = t[:-1]
        out.append(t)
    return out


def _split_long(heading: str, body: str) -> list[tuple[str, str]]:
    if len(body) <= MAX_CHUNK_CHARS:
        return [(heading, body)]
    parts, cur = [], ""
    for para in re.split(r"\n\s*\n", body):
        if cur and len(cur) + len(para) > MAX_CHUNK_CHARS:
            parts.append(cur)
            cur = ""
        cur = f"{cur}\n\n{para}" if cur else para
    if cur:
        parts.append(cur)
    return [(heading if i == 0 else f"{heading} (cont.)", p) for i, p in enumerate(parts)]


def _chunk_markdown(source: str, text: str) -> list[Chunk]:
    chunks: list[Chunk] = []
    title, heading, lines = "", "", []

    def flush() -> None:
        body = "\n".join(lines).strip()
        if body:
            label = " > ".join(x for x in (title, heading) if x) or source
            chunks.extend(Chunk(source, h, b) for h, b in _split_long(label, body))

    in_code = False
    for line in text.splitlines():
        if line.startswith("```"):
            in_code = not in_code
        m = None if in_code else re.match(r"^(#{1,3})\s+(.*)", line)
        if m:
            flush()
            lines = []
            if len(m.group(1)) == 1:
                title, heading = m.group(2).strip(), ""
            else:
                heading = m.group(2).strip()
            continue
        lines.append(line)
    flush()
    return chunks


def _chunk_sql(source: str, text: str) -> list[Chunk]:
    chunks = []
    for stmt in re.split(r";\s*\n", text):
        m = re.search(r"CREATE\s+(?:TABLE|VIEW|PROCEDURE)\s+([\w.\[\]]+)", stmt, re.I)
        if m and stmt.strip():
            chunks.append(Chunk(source, f"DDL {m.group(1)}", stmt.strip()[:MAX_CHUNK_CHARS]))
    return chunks


class DocIndex:
    """Okapi BM25 over heading + text of each chunk."""

    def __init__(self, chunks: list[Chunk], k1: float = 1.4, b: float = 0.75):
        self.chunks = chunks
        self.k1, self.b = k1, b
        self._docs = [Counter(_tokens(f"{c.heading} {c.heading} {c.text}")) for c in chunks]
        self._len = [sum(d.values()) for d in self._docs]
        self._avg = (sum(self._len) / len(self._len)) if self._len else 0.0
        df: Counter[str] = Counter()
        for d in self._docs:
            df.update(d.keys())
        n = len(chunks)
        self._idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    @classmethod
    def from_repo(cls, root: Path = REPO_DIR, files: tuple[str, ...] = DOC_FILES) -> DocIndex:
        chunks: list[Chunk] = []
        for rel in files:
            path = root / rel
            if not path.exists():
                continue
            text = path.read_text(encoding="utf-8")
            chunks += _chunk_sql(rel, text) if rel.endswith(".sql") else _chunk_markdown(rel, text)
        return cls(chunks)

    def search(self, query: str, k: int = 4) -> list[tuple[float, Chunk]]:
        terms = _tokens(query)
        scored = []
        for i, doc in enumerate(self._docs):
            s = 0.0
            for t in terms:
                f = doc.get(t)
                if not f:
                    continue
                norm = f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * self._len[i] / self._avg))
                s += self._idf[t] * norm
            if s > 0:
                scored.append((s, self.chunks[i]))
        scored.sort(key=lambda x: -x[0])
        return scored[:k]
