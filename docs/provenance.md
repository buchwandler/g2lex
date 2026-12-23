# Per-pronunciation provenance sidecar

Status: G2Lex provenance schema version 1. This optional contract supplements, and does not change, the G2Lex Binary Lexicon v1 value format.

## Compatibility and identity

Pronunciation assets remain ordinary G2Lex v1 files. Existing readers and value-only APIs do not open, require, or interpret a provenance sidecar. A producer may distribute one and a consumer may request it explicitly. Absence of the optional sidecar means provenance is unavailable, not that no source exists. A downstream asset or release may impose a stricter requirement independently.

Three identities have distinct scopes:

1. `asset_sha256` is SHA-256 of the exact complete G2Lex asset bytes. It binds a sidecar to the bytes it describes. Repacking or otherwise changing asset bytes requires rebinding, even if logical entries are unchanged.
2. The existing G2Lex `logical_sha256` remains the pronunciation-content identity and is unchanged by provenance.
3. `provenance_sha256` is SHA-256 of the canonical object containing only `source_registry` and `records`. It does not change when identical provenance is rebound to different exact asset bytes.

A source registry digest, when supplied, identifies the source dataset/revision and is not interchangeable with either asset digest. Provenance equality compares canonical provenance payloads, separately from pronunciation-content equality.

## File naming and integrity

For `words.g2lex`, the conventional sidecar path is `words.g2lex.provenance.json`. APIs also accept an explicit sidecar path. This convention is discovery only; a value-only asset open never probes for it.

The sidecar is UTF-8 JSON with deterministic serialization: object keys sorted lexicographically, no insignificant whitespace, Unicode emitted directly, and exactly one trailing LF. Lists have schema-defined order. Records are ordered by their `identity` string; registry keys are ordered lexicographically. The provenance hash uses canonical JSON bytes for `{"source_registry": ..., "records": ...}`, including the trailing LF. Asset binding is checked separately against the exact asset bytes. The complete asset SHA-256 is calculated independently over its exact bytes.

On an explicit provenance open, implementations verify the sidecar schema, canonical payload digest, exact asset digest, record identities, and duplicate identities before returning records. A malformed sidecar or digest failure is corruption. A digest-valid sidecar for other asset bytes is a mismatch. A schema version not supported by the reader is unsupported, not an empty provenance result. Value-only operations remain independent of these errors because they do not open the sidecar.

## Schema version 1

The top-level shape is:

```json
{
  "format": "g2lex.provenance.sidecar",
  "schema": 1,
  "asset_sha256": "<64 lowercase hex characters>",
  "provenance_sha256": "<64 lowercase hex characters>",
  "source_registry": {
    "source-id": {
      "dataset": "stable dataset name",
      "revision": "exact revision or null",
      "sha256": "source dataset digest or null",
      "locale_tags": ["en-US"],
      "license": "license identifier or null",
      "url": "stable source URL or null",
      "attribution": "required attribution or null"
    }
  },
  "records": [
    {
      "identity": "<stable variant occurrence identity>",
      "word": "exact stored spelling",
      "selector": null,
      "variant_index": 0,
      "pronunciation": "opaque exact G2Lex value",
      "encoding": "source or target encoding label, or null",
      "source_ids": ["source-id"],
      "original": {
        "pronunciation": "original value",
        "encoding": "original encoding"
      },
      "method": "sourced",
      "transform": null,
      "derivation": null,
      "uncertainty": null,
      "review": { "status": "unknown", "record": null }
    }
  ]
}
```

All top-level keys shown are required. A record's `selector` is null only for an untagged value; otherwise it is the exact selector tag whose value contains the pronunciation. `variant_index` is zero-based in that selected scalar/ordered value. Scalars have index 0. Tuples use their source order. Identical pronunciation strings at different positions remain distinct. A pronunciation under two selectors has two identities. Null selector values and `WORD_ONLY` entries have no pronunciation occurrence and therefore no variant record.

The `identity` is lowercase hexadecimal SHA-256 of canonical UTF-8 JSON (sorted keys, compact separators, Unicode direct, no trailing LF) for exactly this object:

```json
{
  "word": "exact spelling",
  "selector": null,
  "variant_index": 0,
  "pronunciation": "opaque value"
}
```

The identity is stable while these four fields are unchanged. Reordering variants changes the occurrence identity because its position changes. A producer changing selector assignment, spelling, or value must explicitly remap provenance. Identity is not inferred from the pronunciation string alone.

`source_ids` is a sorted, duplicate-free list of references into `source_registry`; multiple source records may support one deduplicated pronunciation. Empty `source_ids` is allowed only when method/derivation explicitly describes evidence not represented by a source, or provenance is explicitly unknown. Missing historical facts use JSON null or an explicit unknown status; they are never guessed. `original` preserves the exact original spelling/encoding when a conversion occurred, or is null when not applicable/known. `method` is one of `sourced`, `normalized`, `converted`, `generated`, `curated`, or `unknown`. A `transform` object identifies transform/generator name and version separately from the source word inventory. `derivation` and `uncertainty` are opaque language-neutral JSON values. `review.status` is one of `reviewed`, `unreviewed`, or `unknown`; `review.record` is an optional stable reference. No value implies regional attestation, quality, review, or source support unless represented explicitly.

## Python API and interchange

Build a sidecar only after the exact pronunciation asset exists. The builder validates every supplied occurrence against the asset and writes deterministic bytes. A sidecar is optional; ordinary G2Lex opens and value lookups never discover or load it.

```python
from pathlib import Path
import g2lex

asset = Path("en-us.g2lex")
sidecar_path = g2lex.default_sidecar_path(asset)
source_registry = {
    "lexhint": {
        "dataset": "LexHint English Wiktionary inventory",
        "revision": "exact revision",
        "sha256": None,
        "locale_tags": ["en-US"],
        "license": "CC-BY-SA-4.0",
        "url": None,
        "attribution": None,
    }
}
records = [
    g2lex.VariantProvenance(
        word="example",
        pronunciation="EH G Z AE1 M P AH0 L",
        source_ids=("lexhint",),
        method="sourced",
    )
]
g2lex.build_provenance_sidecar(
    asset, records, source_registry=source_registry, output=sidecar_path
)
provenance = g2lex.open_provenance_sidecar(asset)  # uses the conventional sidecar path
with g2lex.open(asset) as lexicon:
    record = lexicon.lookup_provenance("example", sidecar=provenance)
```

`lookup_provenance` accepts an optional `selector`, a zero-based `variant_index`, and `default_tag` (default `DEFAULT`). It returns a record mapping or `None` for an unrecorded/non-pronunciation occurrence. It raises `ProvenanceUnavailableError` when the caller does not provide a sidecar. Corrupt, mismatched and unsupported sidecars have distinct errors. For `CaseAliasMapping`, the record is looked up against the stored owner spelling. For `LayeredLexicon`, pass `{layer_name: sidecar}` so only the winning layer's metadata is consulted.

Export and import preserve sidecar bytes and verify the binding:

```python
g2lex.export_provenance_sidecar(provenance, "provenance-copy.json")
copy = g2lex.import_provenance_sidecar(asset, "provenance-copy.json")
```

Rebuilding an asset changes its exact digest. Use `rebind_provenance_sidecar` only after confirming the records still identify exact values in the rebuilt asset. It rejects missing or changed occurrences. `provenance_sha256` remains stable for unchanged registry/records, while `asset_sha256` changes.

## Lookup contract

Provenance lookup is explicit and returns the metadata for a selected occurrence, not a modified pronunciation value. Callers provide the word, optional selector, variant index, and the same default-selector policy as value lookup. An explicit requested selector is selected when present; otherwise the existing `DEFAULT` fallback is used. Without a requested selector, `DEFAULT` is used when present. If no selector resolves to a pronunciation, no variant record is selected. Scalar values contain index 0; ordered tuples preserve index order. Identical values at different indexes are separately addressable.

A case alias resolves to its stored owner spelling before identity lookup. In a layered lexicon, the first layer containing the word wins; provenance comes only from that layer's sidecar. A lower-priority layer must never supply provenance for a winning value. Sidecars are bound to one exact asset, so a layered consumer associates each sidecar with its layer asset.

A valid sidecar with no matching occurrence returns no record (`None` from a get-style API); it does not assert that the pronunciation is unsourced. An explicit unknown record represents known uncertainty. Requesting provenance without an available sidecar raises `ProvenanceUnavailableError`. Corrupt metadata raises `ProvenanceIntegrityError`; an asset binding mismatch raises `ProvenanceAssetMismatchError`; unsupported schema raises `UnsupportedProvenanceVersionError`. These are distinct from an absent record.

## Producer operations and interchange

`remap_provenance_records(records, remapping)` is the producer boundary for normalization, variant reordering and selector assignment. It requires a target descriptor (`word`, `selector`, `variant_index`, `pronunciation`) for every old identity. No mapping is inferred from word or value alone. When records converge on one occurrence during deduplication or merge, all source IDs are unioned. Differing per-source evidence is retained under a `g2lex.provenance.merge` derivation record; a conflicting method is summarized as `unknown`, and the contributing evidence is preserved. `merge_provenance_sidecars` combines registries and records, rejecting conflicting definitions for a shared source ID. Case aliases refer to their stored owner and do not receive fabricated records. The resulting records are validated against the target asset before a sidecar is written.

`export_provenance_sidecar` and `import_provenance_sidecar` preserve and verify canonical sidecar bytes; the pronunciation asset remains separate and can use existing G2Lex import/export. Rebuilding the pronunciation asset requires an explicit `rebind_provenance_sidecar` call that recomputes `asset_sha256` and validates every record against the new asset. A rebind fails if any referenced word, selector, occurrence index, or exact pronunciation is absent. Existing value-only exports remain value-only and must not silently claim to preserve sidecar metadata.

## Compatibility matrix

| Asset    | Sidecar                            | Existing/value-only reader             | Provenance-aware reader                                  |
| -------- | ---------------------------------- | -------------------------------------- | -------------------------------------------------------- |
| v1 asset | absent                             | Reads values normally                  | Reports provenance unavailable when explicitly requested |
| v1 asset | valid matching v1 sidecar          | Reads values normally; ignores sidecar | Verifies and looks up provenance                         |
| v1 asset | corrupt sidecar                    | Reads values normally; ignores sidecar | Reports integrity error on explicit open                 |
| v1 asset | valid sidecar bound to other bytes | Reads values normally; ignores sidecar | Reports asset mismatch on explicit open                  |
| v1 asset | future sidecar schema              | Reads values normally; ignores sidecar | Reports unsupported schema on explicit open              |

## Implementation measurements

The sidecar is optional and is opened only for explicit provenance work. Benchmark reports should state fixture size and shape, asset bytes, sidecar bytes, sidecar-open verification time, indexed lookup time, and peak/incremental memory. Compare value-only lookup with provenance lookup on the same asset and environment. These are measurements, not universal performance guarantees.

The checked-in deterministic fixture is generated in `tests/test_provenance.py`; the test builds the same asset and records in different input orders and asserts identical sidecar bytes. Reproduce the benchmark with `python -m benchmarks.provenance --entries 1000 --lookups 1000 --samples 5`.

Observed on Python 3.13.17, Linux 6.18.33.2 WSL2 x86_64. This is a small synthetic fixture and a single-machine measurement, not a performance promise.

| Measurement                                          |          Result |
| ---------------------------------------------------- | --------------: |
| Entries / lookups per sample                         |   1,000 / 1,000 |
| G2Lex asset                                          |     9,692 bytes |
| Provenance sidecar                                   |   341,251 bytes |
| Sidecar open and verification, median                |        0.0225 s |
| Sidecar-open peak Python allocations (`tracemalloc`) | 3,228,921 bytes |
| Value-only lookups, median                           |        0.0229 s |
| Provenance lookups, median                           |        0.0502 s |

The measurement includes JSON decoding and building the in-memory identity index on explicit sidecar open. It reports Python allocations, not process RSS. File caching is not controlled, and the sample is not intended to predict downstream asset sizes.
