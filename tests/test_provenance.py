from __future__ import annotations

import json
from pathlib import Path

import pytest

from g2lex.format import pack_typed
from g2lex.provenance import (
    ProvenanceAssetMismatchError,
    ProvenanceIntegrityError,
    ProvenanceUnavailableError,
    UnsupportedProvenanceVersionError,
    VariantProvenance,
    build_provenance_sidecar,
    merge_provenance_sidecars,
    open_provenance_sidecar,
    remap_provenance_records,
    variant_identity,
)
from g2lex.value import WORD_ONLY, TaggedValue

ENTRIES = {
    "duplicate": ("AH0", "AH0"),
    "tagged": TaggedValue((("US", ("T AE1 G", "T AE1 G")), ("DEFAULT", "D IH0 F"))),
    "word": "W ER1 D",
}
SOURCE_REGISTRY = {
    "lexhint": {
        "dataset": "Example pronunciation dataset",
        "revision": "2025-01",
        "sha256": "a" * 64,
        "locale_tags": ["en-US"],
        "license": "CC-BY-SA-4.0",
        "url": "https://example.invalid/data",
        "attribution": "Example attribution",
    }
}
RECORDS = (
    VariantProvenance(
        "duplicate", "AH0", variant_index=1, source_ids=("lexhint",), method="sourced"
    ),
    VariantProvenance(
        "duplicate", "AH0", variant_index=0, source_ids=("lexhint",), method="sourced"
    ),
    VariantProvenance(
        "tagged",
        "T AE1 G",
        selector="US",
        variant_index=1,
        source_ids=("lexhint",),
        method="converted",
        original={"pronunciation": "tag", "encoding": "arpabet"},
        transform={"name": "codec", "version": "2"},
    ),
    VariantProvenance("word", "W ER1 D", method="unknown"),
)


def test_sidecar_is_deterministic_indexed_and_bound_to_asset(tmp_path: Path) -> None:
    asset = pack_typed(ENTRIES)
    sidecar_path = tmp_path / "lexicon.g2lex.provenance.json"
    first = build_provenance_sidecar(
        asset, RECORDS, source_registry=SOURCE_REGISTRY, output=sidecar_path
    )
    second = build_provenance_sidecar(asset, reversed(RECORDS), source_registry=SOURCE_REGISTRY)

    assert sidecar_path.read_bytes() == second.serialized_bytes
    assert first.provenance_sha256 == second.provenance_sha256
    first_record = first.get("duplicate", "AH0", variant_index=0)
    first_record["method"] = "curated"
    assert first.get("duplicate", "AH0", variant_index=0)["method"] == "sourced"
    assert first.get("duplicate", "AH0", variant_index=0)["identity"] == variant_identity(
        "duplicate", "AH0", variant_index=0
    )
    assert first.get("duplicate", "AH0", variant_index=1) is not None
    assert first.get("tagged", "T AE1 G", selector="US", variant_index=1) is not None
    assert first.get("tagged", "T AE1 G", selector="DEFAULT") is None

    opened = open_provenance_sidecar(asset, sidecar_path)
    assert opened.asset_sha256 == first.asset_sha256
    assert opened.provenance_sha256 == first.provenance_sha256
    assert len(opened.records) == 4


def test_sidecar_rejects_mismatched_asset_and_missing_file(tmp_path: Path) -> None:
    asset = pack_typed(ENTRIES)
    path = tmp_path / "asset.provenance.json"
    build_provenance_sidecar(asset, RECORDS, source_registry=SOURCE_REGISTRY, output=path)
    other_asset = pack_typed({**ENTRIES, "other": "OW1 TH ER0"})

    with pytest.raises(ProvenanceAssetMismatchError):
        open_provenance_sidecar(other_asset, path)
    with pytest.raises(ProvenanceUnavailableError):
        open_provenance_sidecar(asset, tmp_path / "missing.json")


def test_sidecar_rejects_corruption_and_unsupported_schema(tmp_path: Path) -> None:
    asset = pack_typed(ENTRIES)
    path = tmp_path / "asset.provenance.json"
    build_provenance_sidecar(asset, RECORDS, source_registry=SOURCE_REGISTRY, output=path)
    original = path.read_bytes()

    path.write_bytes(original + b" ")
    with pytest.raises(ProvenanceIntegrityError):
        open_provenance_sidecar(asset, path)

    payload = json.loads(original)
    payload["schema"] = 2
    payload["future_field"] = "reader must classify the version first"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(UnsupportedProvenanceVersionError):
        open_provenance_sidecar(asset, path)


def test_invalid_registry_is_reported_as_sidecar_integrity_error(tmp_path: Path) -> None:
    asset = pack_typed(ENTRIES)
    path = tmp_path / "asset.provenance.json"
    build_provenance_sidecar(asset, RECORDS, source_registry=SOURCE_REGISTRY, output=path)
    payload = json.loads(path.read_bytes())
    payload["source_registry"]["lexhint"]["dataset"] = None
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ProvenanceIntegrityError, match="needs a dataset name"):
        open_provenance_sidecar(asset, path)


def test_lexicon_accepts_explicit_sidecar_path_and_keeps_value_reads_independent(
    tmp_path: Path,
) -> None:
    from g2lex.lexicon import open_lexicon

    asset_path = tmp_path / "asset.g2lex"
    asset_path.write_bytes(pack_typed({"word": "W ER1 D"}))
    sidecar_path = asset_path.with_name(asset_path.name + ".provenance.json")
    build_provenance_sidecar(
        asset_path,
        [VariantProvenance("word", "W ER1 D", method="sourced")],
        output=sidecar_path,
    )
    with open_lexicon(asset_path) as lexicon:
        assert lexicon.lookup("word") == "W ER1 D"
        result = lexicon.lookup_provenance("word", sidecar=sidecar_path)
        assert result is not None
        assert result["pronunciation"] == "W ER1 D"


def test_sidecar_builder_rejects_stale_occurrences_and_sources() -> None:
    asset = pack_typed(ENTRIES)
    with pytest.raises(ValueError, match="does not match the asset occurrence"):
        build_provenance_sidecar(
            asset,
            [VariantProvenance("duplicate", "AH0", variant_index=2)],
        )
    with pytest.raises(ValueError, match="unknown sources"):
        build_provenance_sidecar(
            asset,
            [VariantProvenance("word", "W ER1 D", source_ids=("missing",))],
        )


def test_lexicon_lookup_selects_exact_variant_and_default_selector() -> None:
    from g2lex.lexicon import open_bytes
    from g2lex.provenance import ProvenanceUnavailableError

    entries = {
        "word": "W ER1 D",
        "ordered": ("OW1", "OW1"),
        "tagged": TaggedValue((("US", ("T AE1 G", "T AE1 G")), ("DEFAULT", "D IH0 F"))),
        "null": TaggedValue((("US", None),)),
        "membership": WORD_ONLY,
    }
    asset = pack_typed(entries)
    records = [
        VariantProvenance("word", "W ER1 D", method="sourced"),
        VariantProvenance("ordered", "OW1", variant_index=1, method="generated"),
        VariantProvenance("tagged", "T AE1 G", selector="US", variant_index=1, method="curated"),
        VariantProvenance("tagged", "D IH0 F", selector="DEFAULT", method="unknown"),
    ]
    sidecar = build_provenance_sidecar(asset, records)
    lexicon = open_bytes(asset)
    try:
        assert (
            lexicon.lookup_provenance("ordered", sidecar=sidecar, variant_index=1)["method"]
            == "generated"
        )
        assert lexicon.lookup_provenance("ordered", sidecar=sidecar, variant_index=0) is None
        assert (
            lexicon.lookup_provenance("tagged", sidecar=sidecar, selector="US", variant_index=1)[
                "method"
            ]
            == "curated"
        )
        assert (
            lexicon.lookup_provenance("tagged", sidecar=sidecar, selector="UNKNOWN")["method"]
            == "unknown"
        )
        assert lexicon.lookup_provenance("null", sidecar=sidecar, selector="US") is None
        assert lexicon.lookup_provenance("membership", sidecar=sidecar) is None
        with pytest.raises(ProvenanceUnavailableError):
            lexicon.lookup_provenance("word")
    finally:
        lexicon.close()


def test_case_alias_provenance_uses_owner_spelling() -> None:
    from g2lex import CaseAliasMapping, open_bytes

    asset = pack_typed({"word": "W ER1 D"})
    sidecar = build_provenance_sidecar(
        asset, [VariantProvenance("word", "W ER1 D", method="sourced")]
    )
    lexicon = open_bytes(asset)
    aliases = CaseAliasMapping(lexicon)
    try:
        result = aliases.lookup_provenance("Word", sidecar=sidecar)
        assert result is not None
        assert result["word"] == "word"
    finally:
        aliases.close()


def test_layered_provenance_uses_only_the_winning_layer() -> None:
    from g2lex import LayeredLexicon, LexiconLayer, open_bytes

    first_asset = pack_typed({"word": "FIRST"})
    second_asset = pack_typed({"word": "SECOND"})
    first_sidecar = build_provenance_sidecar(
        first_asset,
        [VariantProvenance("word", "FIRST", source_ids=("first",), method="sourced")],
        source_registry={
            "first": {
                "dataset": "first source",
                "revision": None,
                "sha256": None,
                "locale_tags": [],
                "license": None,
                "url": None,
                "attribution": None,
            }
        },
    )
    second_sidecar = build_provenance_sidecar(
        second_asset,
        [VariantProvenance("word", "SECOND", source_ids=("second",), method="sourced")],
        source_registry={
            "second": {
                "dataset": "second source",
                "revision": None,
                "sha256": None,
                "locale_tags": [],
                "license": None,
                "url": None,
                "attribution": None,
            }
        },
    )
    first = open_bytes(first_asset)
    second = open_bytes(second_asset)
    layered = LayeredLexicon([LexiconLayer("first", first, {}), LexiconLayer("second", second, {})])
    try:
        result = layered.lookup_provenance(
            "word", sidecar={"first": first_sidecar, "second": second_sidecar}
        )
        assert result is not None
        assert result["pronunciation"] == "FIRST"
        assert result["source_ids"] == ["first"]
    finally:
        layered.close()


def test_remapping_requires_explicit_targets_and_preserves_metadata() -> None:
    old_asset = pack_typed({"spelling": "OLD"})
    new_asset = pack_typed({"normalized": TaggedValue((("US", "NEW"),))})
    source = VariantProvenance(
        "spelling",
        "OLD",
        method="converted",
        source_ids=("source",),
        original={"pronunciation": "old-original", "encoding": "legacy"},
        transform={"name": "normalizer", "version": "1"},
    )
    source_sidecar = build_provenance_sidecar(
        old_asset,
        [source],
        source_registry={
            "source": {
                "dataset": "source",
                "revision": None,
                "sha256": None,
                "locale_tags": [],
                "license": None,
                "url": None,
                "attribution": None,
            }
        },
    )
    record = source_sidecar.records[0]
    target = {
        "word": "normalized",
        "selector": "US",
        "variant_index": 0,
        "pronunciation": "NEW",
    }
    with pytest.raises(ValueError, match="remapping must cover every identity"):
        remap_provenance_records([record], {})
    remapped = remap_provenance_records([record], {record["identity"]: target})
    rebound = build_provenance_sidecar(
        new_asset,
        remapped,
        source_registry=source_sidecar.source_registry,
    )
    result = rebound.get("normalized", "NEW", selector="US")
    assert result is not None
    assert result["original"] == {"pronunciation": "old-original", "encoding": "legacy"}
    assert result["transform"] == {"name": "normalizer", "version": "1"}


def test_merge_deduplicates_occurrences_without_losing_source_evidence() -> None:

    def source_registry(dataset: str) -> dict[str, dict[str, object]]:
        return {
            dataset: {
                "dataset": dataset,
                "revision": None,
                "sha256": None,
                "locale_tags": [],
                "license": None,
                "url": None,
                "attribution": None,
            }
        }

    left_asset = pack_typed({"left": "SAME"})
    right_asset = pack_typed({"right": "SAME"})
    target_asset = pack_typed({"merged": ("SAME",)})
    left = build_provenance_sidecar(
        left_asset,
        [VariantProvenance("left", "SAME", source_ids=("left-source",), method="sourced")],
        source_registry=source_registry("left-source"),
    )
    right = build_provenance_sidecar(
        right_asset,
        [VariantProvenance("right", "SAME", source_ids=("right-source",), method="sourced")],
        source_registry=source_registry("right-source"),
    )
    remapping = {
        record["identity"]: {
            "word": "merged",
            "selector": None,
            "variant_index": 0,
            "pronunciation": "SAME",
        }
        for sidecar in (left, right)
        for record in sidecar.records
    }

    merged = merge_provenance_sidecars((left, right), target_asset, remapping=remapping)
    record = merged.get("merged", "SAME")
    assert record is not None
    assert record["source_ids"] == ["left-source", "right-source"]
    assert record["derivation"]["kind"] == "g2lex.provenance.merge"
    assert len(record["derivation"]["evidence"]) == 2


def test_provenance_identity_export_import_and_rebinding_are_separate_from_content(
    tmp_path: Path,
) -> None:
    from g2lex import (
        compare_provenance,
        export_provenance_sidecar,
        import_provenance_sidecar,
        rebind_provenance_sidecar,
    )
    from g2lex.lexicon import open_bytes

    entries = {"word": ("W ER1 D", "W ER1 D")}
    original_asset = pack_typed(entries)
    rebuilt_asset = pack_typed(entries, compression="none")
    assert original_asset != rebuilt_asset
    with open_bytes(original_asset) as first, open_bytes(rebuilt_asset) as rebuilt:
        assert first.metadata["logical_sha256"] == rebuilt.metadata["logical_sha256"]
        assert first["word"] == rebuilt["word"]

    record = VariantProvenance("word", "W ER1 D", variant_index=1, method="sourced")
    original_sidecar = build_provenance_sidecar(original_asset, [record])
    exported_path = tmp_path / "exported.provenance.json"
    export_provenance_sidecar(original_sidecar, exported_path)
    imported = import_provenance_sidecar(original_asset, exported_path)
    assert imported.serialized_bytes == original_sidecar.serialized_bytes

    with pytest.raises(ProvenanceAssetMismatchError):
        open_provenance_sidecar(rebuilt_asset, exported_path)
    rebound = rebind_provenance_sidecar(imported, rebuilt_asset)
    assert rebound.provenance_sha256 == imported.provenance_sha256
    comparison = compare_provenance(imported, rebound)
    assert comparison["same_provenance"] is True
    assert comparison["left_asset_sha256"] != comparison["right_asset_sha256"]
    assert rebound.get("word", "W ER1 D", variant_index=1) is not None
