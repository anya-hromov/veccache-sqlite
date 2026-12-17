"""SQLite-backed cache for text embedding responses.

Entries are keyed by the SHA-256 digest of the normalized request text, so a
repeated prompt resolves locally instead of calling an embedding provider. The
bundled embedder expands that digest into a deterministic float vector and
keeps the tool runnable with the standard library alone.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT_DIM = 16
DEFAULT_MODEL = "local-hash-v1"
MIN_DIM = 2
MAX_DIM = 256

SCHEMA = """
CREATE TABLE IF NOT EXISTS vectors (
    content_hash TEXT PRIMARY KEY,
    text         TEXT NOT NULL,
    model        TEXT NOT NULL,
    dim          INTEGER NOT NULL,
    vector       TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    hits         INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_vectors_model ON vectors (model);
"""


@dataclass(frozen=True)
class VectorRecord:
    """A single cached embedding response."""

    content_hash: str
    text: str
    model: str
    vector: list[float]
    created_at: str
    hits: int = 0

    @property
    def dim(self) -> int:
        return len(self.vector)

    def to_row(self) -> tuple:
        return (
            self.content_hash,
            self.text,
            self.model,
            self.dim,
            json.dumps(self.vector),
            self.created_at,
            self.hits,
        )

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "VectorRecord":
        return cls(
            content_hash=row["content_hash"],
            text=row["text"],
            model=row["model"],
            vector=json.loads(row["vector"]),
            created_at=row["created_at"],
            hits=row["hits"],
        )

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["dim"] = self.dim
        return payload


def normalize_text(text: str) -> str:
    """Collapse whitespace and lowercase so cosmetic edits share a key."""
    return " ".join(text.split()).lower()


def content_hash(text: str) -> str:
    """Return the SHA-256 digest of the normalized text."""
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def check_dim(dim: int) -> int:
    if not MIN_DIM <= dim <= MAX_DIM:
        raise ValueError(f"dim must be between {MIN_DIM} and {MAX_DIM}")
    return dim


def embed(text: str, dim: int = DEFAULT_DIM) -> list[float]:
    """Expand the content digest into a deterministic float vector."""
    width = check_dim(dim)
    seed = content_hash(text).encode("ascii")
    values: list[float] = []
    counter = 0
    while len(values) < width:
        block = hashlib.sha256(seed + counter.to_bytes(4, "big")).digest()
        for offset in range(0, len(block), 2):
            if len(values) == width:
                break
            raw = int.from_bytes(block[offset : offset + 2], "big")
            values.append(round(raw / 32767.5 - 1.0, 6))
        counter += 1
    return values


class Cache:
    """sqlite3 wrapper around the vectors table."""

    def __init__(self, path: str | Path, dim: int = DEFAULT_DIM, model: str = DEFAULT_MODEL):
        self.path = Path(path)
        self.dim = check_dim(dim)
        self.model = model
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def __enter__(self) -> "Cache":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        self._conn.close()

    def put(self, text: str, model: str | None = None) -> VectorRecord:
        record = VectorRecord(
            content_hash=content_hash(text),
            text=text,
            model=model or self.model,
            vector=embed(text, self.dim),
            created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        self._conn.execute(
            """
            INSERT INTO vectors (content_hash, text, model, dim, vector, created_at, hits)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(content_hash) DO UPDATE SET
                text = excluded.text,
                model = excluded.model,
                dim = excluded.dim,
                vector = excluded.vector,
                created_at = excluded.created_at,
                hits = 0
            """,
            record.to_row(),
        )
        self._conn.commit()
        return record

    def get(self, text: str) -> VectorRecord | None:
        key = content_hash(text)
        row = self._conn.execute(
            "SELECT * FROM vectors WHERE content_hash = ?", (key,)
        ).fetchone()
        if row is None:
            return None
        self._conn.execute(
            "UPDATE vectors SET hits = hits + 1 WHERE content_hash = ?", (key,)
        )
        self._conn.commit()
        stored = VectorRecord.from_row(row)
        return VectorRecord(
            content_hash=stored.content_hash,
            text=stored.text,
            model=stored.model,
            vector=stored.vector,
            created_at=stored.created_at,
            hits=stored.hits + 1,
        )

    def stats(self) -> dict:
        totals = self._conn.execute(
            """
            SELECT COUNT(*) AS entries,
                   COALESCE(SUM(hits), 0) AS hits,
                   COALESCE(AVG(dim), 0) AS avg_dim
            FROM vectors
            """
        ).fetchone()
        models = [
            row["model"]
            for row in self._conn.execute(
                "SELECT model, COUNT(*) AS n FROM vectors GROUP BY model ORDER BY n DESC, model"
            )
        ]
        return {
            "entries": totals["entries"],
            "hits": totals["hits"],
            "avg_dim": round(totals["avg_dim"], 2),
            "models": models,
        }

    def purge(self, older_than_days: int = 30) -> int:
        cutoff = datetime.now(timezone.utc) - timedelta(days=max(older_than_days, 0))
        cursor = self._conn.execute(
            "DELETE FROM vectors WHERE created_at < ?",
            (cutoff.isoformat(timespec="seconds"),),
        )
        self._conn.commit()
        return cursor.rowcount


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="veccache", description="SQLite cache for text embedding responses"
    )
    parser.add_argument("--db", default="cache.db", help="path to the sqlite database")
    parser.add_argument("--dim", type=int, default=DEFAULT_DIM, help="vector width for new rows")
    sub = parser.add_subparsers(dest="command", required=True)

    get_cmd = sub.add_parser("get", help="look up a prompt, computing it on a miss")
    get_cmd.add_argument("text")
    get_cmd.add_argument("--json", action="store_true", help="print the full record")

    put_cmd = sub.add_parser("put", help="store or refresh a vector")
    put_cmd.add_argument("text")

    sub.add_parser("stats", help="summarize cache contents")

    purge_cmd = sub.add_parser("purge", help="delete rows older than a cutoff")
    purge_cmd.add_argument("--older-than", type=int, default=30, dest="older_than")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    with Cache(args.db, dim=args.dim) as cache:
        if args.command == "get":
            record = cache.get(args.text)
            hit = record is not None
            if record is None:
                record = cache.put(args.text)
            if args.json:
                payload = record.to_dict()
                payload["hit"] = hit
                print(json.dumps(payload, indent=2, sort_keys=True))
            else:
                status = "hit" if hit else "miss"
                print(f"{status} {record.content_hash[:12]} dim={record.dim} model={record.model}")
            return 0
        if args.command == "put":
            record = cache.put(args.text)
            print(f"stored {record.content_hash[:12]} dim={record.dim} model={record.model}")
            return 0
        if args.command == "stats":
            print(json.dumps(cache.stats(), indent=2, sort_keys=True))
            return 0
        if args.command == "purge":
            removed = cache.purge(args.older_than)
            print(f"removed {removed} entries older than {args.older_than} days")
            return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
