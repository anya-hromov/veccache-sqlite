# veccache-sqlite

A small SQLite-backed cache for text embedding responses. Requests are keyed
by the SHA-256 digest of the normalized prompt text, so repeated lookups return
the stored vector without contacting a model provider.

## Quick start

```console
$ python -m veccache --db cache.db get "nightly log archive rotated"
miss 4c1f0b8d9a21 dim=16 model=local-hash-v1

$ python -m veccache --db cache.db get "Nightly   log archive rotated"
hit 4c1f0b8d9a21 dim=16 model=local-hash-v1
```

The first call computes a vector and stores it; the second matches after case
and whitespace normalization. Run from a checkout with `src/` on `PYTHONPATH`,
or install the package and use the `veccache` entry point.

## How it works

1. `normalize_text` collapses whitespace and lowercases the prompt.
2. `content_hash` digests the normalized text with SHA-256; the digest is the
   primary key of the `vectors` table.
3. `embed` expands that digest into a fixed-width float vector, standing in for
   a provider response during local runs.
4. `get` bumps a hit counter; `put` upserts text, model, width, and timestamp.

## Commands

| Command | Purpose |
| --- | --- |
| `get TEXT` | Return the cached vector, computing and storing it on a miss |
| `put TEXT` | Store or refresh a vector without reading |
| `stats` | Print entry count, total hits, mean width, and models |
| `purge` | Delete rows older than `--older-than` days (default 30) |

Global options: `--db PATH` (default `cache.db`) and `--dim N` (2..256, default
16). `get --json` prints the whole record with a `hit` flag.

## Output

```console
$ python -m veccache --db cache.db stats
{
  "avg_dim": 16.0,
  "entries": 2,
  "hits": 3,
  "models": [
    "local-hash-v1"
  ]
}
```

## Project layout

- `src/veccache.py` — record model, hashing, embedder, cache, CLI
- `tests/test_veccache.py` — unit and CLI coverage
- `docs/design.md` — keying, hit accounting, retention notes

## Development

```console
$ python -m unittest discover -s tests -v
$ python -m py_compile src/veccache.py
```

## Limitations

The built-in embedder is a deterministic stand-in, not a semantic model: cached
vectors are reproducible but carry no meaning. There is no eviction beyond
`purge`, and the SQLite file allows a single writer. To back the cache with a
real provider, write its vectors through `put` and record the provider name in
the `model` column.
