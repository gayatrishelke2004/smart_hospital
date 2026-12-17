"""RAG knowledge base (Phase 12 step 2).

- Chunking: each markdown section (## heading) is one chunk, with title, section and a
  citation id "<file>#<section-slug>".
- Retrieval: Azure AI Search hybrid (keyword + vector) when SEARCH_ENDPOINT is set,
  otherwise a local BM25 retriever over the same chunks (offline development and tests).
Every retrieval is a rag.retrieve span with index, k, hits and latency_ms.
"""
from __future__ import annotations

import math
import os
import re
import time
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from shcommon.telemetry import get_tracer

KNOWLEDGE_DIR = Path(os.environ.get("KNOWLEDGE_DIR", Path(__file__).resolve().parents[2] / "data" / "knowledge"))
_WORD = re.compile(r"[a-z0-9_]+")
_STOP = set("a an the and or of to in on for is are be with at by from as it this that your you i we our can do does".split())


@dataclass
class Chunk:
    id: str
    title: str
    section: str
    text: str
    source_file: str
    audience: str

    @property
    def citation(self) -> str:
        return f"{self.source_file}#{slug(self.section)}"


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


SYNONYMS = {"icu": "intensive care", "er": "emergency", "opd": "outpatient clinics", "skin": "dermatology",
            "heart": "cardiology", "bill": "payments invoice", "timings": "hours", "visit": "visiting", "nsaid": "ibuprofen aspirin"}


def tokenize(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.lower()) if w not in _STOP]


def expand_query(q: str) -> str:
    extra = [SYNONYMS[w] for w in _WORD.findall(q.lower()) if w in SYNONYMS]
    return " ".join([q, *extra])


def parse_markdown(path: Path) -> list[Chunk]:
    raw = path.read_text(encoding="utf-8")
    meta: dict[str, str] = {}
    if raw.startswith("---"):
        _, fm, raw = raw.split("---", 2)
        for line in fm.strip().splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip()
    chunks, section, buf = [], None, []
    for line in raw.splitlines():
        if line.startswith("## "):
            if section and buf:
                chunks.append((section, "\n".join(buf).strip()))
            section, buf = line[3:].strip(), []
        elif section is not None and not line.startswith("# "):
            buf.append(line)
    if section and buf:
        chunks.append((section, "\n".join(buf).strip()))
    title = meta.get("title", path.stem)
    return [Chunk(id=f"{path.stem}-{i}", title=title, section=s, text=t, source_file=path.name,
                  audience=meta.get("audience", "public")) for i, (s, t) in enumerate(chunks) if t]


@lru_cache
def load_chunks() -> list[Chunk]:
    out: list[Chunk] = []
    for p in sorted(KNOWLEDGE_DIR.glob("*.md")):
        out.extend(parse_markdown(p))
    return out


class LocalRetriever:
    """BM25 over section chunks."""

    def __init__(self, chunks: list[Chunk] | None = None, k1: float = 1.5, b: float = 0.75):
        self.chunks = chunks or load_chunks()
        self.docs = [tokenize(f"{c.title} {c.section} {c.section} {c.text}") for c in self.chunks]
        self.df: Counter[str] = Counter()
        for d in self.docs:
            self.df.update(set(d))
        self.avg = sum(len(d) for d in self.docs) / max(1, len(self.docs))
        self.k1, self.b, self.n = k1, b, len(self.docs)

    def search(self, query: str, k: int = 3, audience: str | None = None) -> list[tuple[Chunk, float]]:
        q = tokenize(expand_query(query))
        scored = []
        for c, d in zip(self.chunks, self.docs):
            if audience == "public" and c.audience != "public":
                continue
            tf = Counter(d)
            score = 0.0
            for t in q:
                if t not in tf:
                    continue
                idf = math.log(1 + (self.n - self.df[t] + 0.5) / (self.df[t] + 0.5))
                score += idf * tf[t] * (self.k1 + 1) / (tf[t] + self.k1 * (1 - self.b + self.b * len(d) / self.avg))
            if score > 0:
                scored.append((c, score))
        return sorted(scored, key=lambda x: -x[1])[:k]


class AzureSearchRetriever:
    """Hybrid search against the Azure AI Search index built by agents/rag/ingest.py."""

    def __init__(self) -> None:
        from azure.identity import DefaultAzureCredential
        from azure.search.documents import SearchClient

        self.index = os.environ.get("SEARCH_INDEX", "hospital-knowledge")
        self.client = SearchClient(os.environ["SEARCH_ENDPOINT"], self.index, DefaultAzureCredential())

    def search(self, query: str, k: int = 3, audience: str | None = None) -> list[tuple[Chunk, float]]:
        from azure.search.documents.models import VectorizedQuery

        from .ingest import embed

        flt = "audience eq 'public'" if audience == "public" else None
        vq = VectorizedQuery(vector=embed([query])[0], k_nearest_neighbors=k, fields="embedding")
        results = self.client.search(search_text=query, vector_queries=[vq], filter=flt, top=k,
                                     select=["id", "title", "section", "content", "source_file", "audience"])
        return [(Chunk(id=r["id"], title=r["title"], section=r["section"], text=r["content"], source_file=r["source_file"],
                       audience=r["audience"]), r["@search.score"]) for r in results]


_retriever = None


def retriever():
    global _retriever
    if _retriever is None:
        _retriever = AzureSearchRetriever() if os.environ.get("SEARCH_ENDPOINT") else LocalRetriever()
    return _retriever


def retrieve(query: str, k: int = 3, audience: str | None = None) -> list[dict]:
    start = time.perf_counter()
    with get_tracer().start_as_current_span("rag.retrieve") as span:
        r = retriever()
        hits = r.search(query, k=k, audience=audience)
        span.set_attribute("index", getattr(r, "index", "local-bm25"))
        span.set_attribute("k", k)
        span.set_attribute("hits", len(hits))
        span.set_attribute("latency_ms", round((time.perf_counter() - start) * 1000, 1))
        return [{"text": c.text, "title": c.title, "section": c.section, "citation": c.citation, "score": round(s, 3)}
                for c, s in hits]
