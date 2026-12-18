# Keying and retention notes

## Scope

The cache answers one question: given a prompt that was embedded before, can the
vector be served from local disk? Ranking, similarity search, and provider
orchestration stay outside the tool.

## Key derivation

Normalization runs before hashing: runs of whitespace collapse to a single
space and the text is lowercased. The SHA-256 digest of that form becomes the
primary key, so `"Nightly  Build"` and `" nightly build "` share one row.

The digest is treated as an opaque identifier. The raw prompt is stored next to
it so that `stats` output and manual inspection stay readable without
recomputing keys by hand.

## Deterministic stand-in embedder

`embed` expands the digest into a float vector of the requested width. Each
two-byte window maps into the closed interval [-1, 1]. The result is stable
across processes and Python versions, which makes test assertions exact.

This is not a semantic model. Two prompts with similar meaning but different
wording receive unrelated vectors; only exact repeats after normalization hit
the cache.

## Hit accounting

`get` increments the `hits` column in the same transaction that reads the row.
`put` upserts the row and resets `hits` to zero, so a refreshed vector counts as
new. The counter is advisory and never gates eviction.

## Retention

`purge --older-than N` deletes rows whose `created_at` predates the cutoff in
UTC. The default of 30 days suits batch pipelines that re-embed weekly. There is
no background sweep; callers schedule purge themselves.

## Known limits

- SQLite permits one writer at a time; concurrent writers retry at the caller.
- The table grows without bound until `purge` runs.
- Model identity is stored per row but not enforced by the schema, so two
  providers can share one database if their widths match.
- Only exact normalized matches are served; near-duplicate prompts miss.
