"""Optional, deterministic per-pronunciation provenance sidecars."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from .lexicon import Lexicon, open_bytes, open_lexicon
from .value import WORD_ONLY, TaggedValue

FORMAT = "g2lex.provenance.sidecar"
SCHEMA = 1
SIDECAR_SUFFIX = ".provenance.json"
_METHODS = frozenset({"sourced", "normalized", "converted", "generated", "curated", "unknown"})
_REVIEW_STATUSES = frozenset({"reviewed", "unreviewed", "unknown"})
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_TOP_LEVEL_KEYS = frozenset(
    {"format", "schema", "asset_sha256", "provenance_sha256", "source_registry", "records"}
)
_RECORD_FIELDS = frozenset(
    {
        "identity",
        "word",
        "selector",
        "variant_index",
        "pronunciation",
        "encoding",
        "source_ids",
        "original",
        "method",
        "transform",
        "derivation",
        "uncertainty",
        "review",
    }
)
_SOURCE_FIELDS = frozenset(
    {"dataset", "revision", "sha256", "locale_tags", "license", "url", "attribution"}
)


class ProvenanceError(ValueError):
    """Base error for invalid or unavailable provenance metadata."""


class ProvenanceUnavailableError(ProvenanceError):
    """Raised when a caller explicitly requests provenance without a sidecar."""


class ProvenanceIntegrityError(ProvenanceError):
    """Raised when sidecar bytes, schema fields, or record identities are invalid."""


class ProvenanceAssetMismatchError(ProvenanceError):
    """Raised when a valid sidecar is bound to different asset bytes."""


class UnsupportedProvenanceVersionError(ProvenanceError):
    """Raised when a sidecar uses a schema version this reader does not support."""


@dataclass(frozen=True, slots=True)
class VariantProvenance:
    """Evidence for one exact pronunciation occurrence in a lexicon value."""

    word: str
    pronunciation: str
    selector: str | None = None
    variant_index: int = 0
    encoding: str | None = None
    source_ids: tuple[str, ...] = ()
    original: object = None
    method: str = "unknown"
    transform: Mapping[str, object] | None = None
    derivation: object = None
    uncertainty: object = None
    review_status: str = "unknown"
    review_record: str | None = None

    @property
    def identity(self) -> str:
        return variant_identity(
            self.word,
            self.pronunciation,
            selector=self.selector,
            variant_index=self.variant_index,
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "identity": self.identity,
            "word": self.word,
            "selector": self.selector,
            "variant_index": self.variant_index,
            "pronunciation": self.pronunciation,
            "encoding": self.encoding,
            "source_ids": sorted(set(self.source_ids)),
            "original": self.original,
            "method": self.method,
            "transform": None if self.transform is None else dict(self.transform),
            "derivation": self.derivation,
            "uncertainty": self.uncertainty,
            "review": {"status": self.review_status, "record": self.review_record},
        }


def _canonical_json(value: object, *, newline: bool = True) -> bytes:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return (text + ("\n" if newline else "")).encode("utf-8")


def _without_duplicate_json_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ProvenanceIntegrityError(f"duplicate JSON object key: {key!r}")
        result[key] = value
    return result


def _json_value(value: object, label: str) -> None:
    try:
        json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must contain JSON-compatible values") from exc


def variant_identity(
    word: str,
    pronunciation: str,
    *,
    selector: str | None = None,
    variant_index: int = 0,
) -> str:
    """Return the stable identity for one selector-scoped pronunciation occurrence."""
    if not isinstance(word, str) or not isinstance(pronunciation, str):
        raise TypeError("word and pronunciation must be strings")
    if selector is not None and not isinstance(selector, str):
        raise TypeError("selector must be a string or None")
    if type(variant_index) is not int or variant_index < 0:
        raise ValueError("variant_index must be a non-negative integer")
    identity_fields = {
        "word": word,
        "selector": selector,
        "variant_index": variant_index,
        "pronunciation": pronunciation,
    }
    return hashlib.sha256(_canonical_json(identity_fields, newline=False)).hexdigest()


def default_sidecar_path(asset: str | Path) -> Path:
    """Return the conventional adjacent sidecar path for an asset."""
    path = Path(asset)
    return path.with_name(path.name + SIDECAR_SUFFIX)


def _asset_sha256(asset: str | Path | bytes | bytearray | memoryview) -> str:
    if isinstance(asset, (str, Path)):
        digest = hashlib.sha256()
        with Path(asset).open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()
    if isinstance(asset, (bytes, bytearray, memoryview)):
        return hashlib.sha256(asset).hexdigest()
    raise TypeError("asset must be a path or bytes-like object")


def _open_asset(asset: str | Path | bytes | bytearray | memoryview) -> tuple[Lexicon, bool]:
    if isinstance(asset, (str, Path)):
        return open_lexicon(asset), True
    if isinstance(asset, (bytes, bytearray, memoryview)):
        return open_bytes(asset), True
    raise TypeError("asset must be a path or bytes-like object")


def _validate_source_registry(registry: object) -> dict[str, dict[str, object]]:
    if not isinstance(registry, Mapping):
        raise TypeError("source_registry must be an object")
    normalized: dict[str, dict[str, object]] = {}
    for source_id, raw in registry.items():
        if not isinstance(source_id, str) or not source_id:
            raise ValueError("source registry IDs must be non-empty strings")
        if not isinstance(raw, Mapping) or set(raw) != _SOURCE_FIELDS:
            raise ValueError(f"source {source_id!r} has invalid registry fields")
        source = dict(raw)
        if not isinstance(source["dataset"], str) or not source["dataset"]:
            raise ValueError(f"source {source_id!r} needs a dataset name")
        for field in ("revision", "sha256", "license", "url", "attribution"):
            if source[field] is not None and not isinstance(source[field], str):
                raise ValueError(f"source {source_id!r} field {field!r} must be a string or null")
        digest = source["sha256"]
        if digest is not None and (not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest)):
            raise ValueError(f"source {source_id!r} has an invalid sha256")
        locales = source["locale_tags"]
        if not isinstance(locales, list) or not all(isinstance(item, str) for item in locales):
            raise ValueError(f"source {source_id!r} locale_tags must be a list of strings")
        source["locale_tags"] = sorted(set(locales))
        normalized[source_id] = source
    return dict(sorted(normalized.items()))


def _normalize_record(raw: VariantProvenance | Mapping[str, object]) -> dict[str, object]:
    if isinstance(raw, VariantProvenance):
        record = raw.as_dict()
    elif isinstance(raw, Mapping):
        record = dict(raw)
    else:
        raise TypeError("records must be VariantProvenance values or mappings")
    identity = record.pop("identity", None)
    review = record.pop("review", None)
    if not isinstance(review, Mapping) or set(review) != {"status", "record"}:
        raise ValueError("record review must contain status and record")
    review_status = review["status"]
    review_record = review["record"]
    if review_status not in _REVIEW_STATUSES:
        raise ValueError("review status must be reviewed, unreviewed, or unknown")
    if review_record is not None and not isinstance(review_record, str):
        raise ValueError("review record must be a string or null")
    if set(record) != _RECORD_FIELDS - {"identity", "review"}:
        raise ValueError("provenance record has invalid fields")
    word = record["word"]
    pronunciation = record["pronunciation"]
    selector = record["selector"]
    index = record["variant_index"]
    if not isinstance(word, str) or not isinstance(pronunciation, str):
        raise TypeError("record word and pronunciation must be strings")
    if selector is not None and not isinstance(selector, str):
        raise ValueError("record selector must be a string or null")
    if type(index) is not int or index < 0:
        raise ValueError("record variant_index must be a non-negative integer")
    if record["encoding"] is not None and not isinstance(record["encoding"], str):
        raise ValueError("record encoding must be a string or null")
    source_ids = record["source_ids"]
    if not isinstance(source_ids, (list, tuple)) or not all(
        isinstance(source_id, str) and source_id for source_id in source_ids
    ):
        raise ValueError("record source_ids must be strings")
    record["source_ids"] = sorted(set(source_ids))
    method = record["method"]
    if method not in _METHODS:
        raise ValueError(f"unsupported provenance method: {method!r}")
    transform = record["transform"]
    if transform is not None and (
        not isinstance(transform, Mapping)
        or not isinstance(transform.get("name"), str)
        or not isinstance(transform.get("version"), str)
    ):
        raise ValueError("transform must be null or an object with string name and version")
    if transform is not None:
        record["transform"] = dict(transform)
    _json_value(record, "provenance record")
    expected_identity = variant_identity(
        word, pronunciation, selector=selector, variant_index=index
    )
    if identity is not None and identity != expected_identity:
        raise ValueError("record identity does not match its variant fields")
    return {
        **record,
        "identity": expected_identity,
        "review": {"status": review_status, "record": review_record},
    }


def _record_matches_asset(record: Mapping[str, object], asset: Lexicon) -> bool:
    word = record["word"]
    if word not in asset:
        return False
    value = asset[word]
    selector = record["selector"]
    if selector is None:
        if isinstance(value, TaggedValue):
            return False
        selected = value
    else:
        if not isinstance(value, TaggedValue) or selector not in value:
            return False
        selected = value[selector]
    if selected is None or selected is WORD_ONLY:
        return False
    if isinstance(selected, str):
        return record["variant_index"] == 0 and record["pronunciation"] == selected
    if isinstance(selected, tuple):
        index = record["variant_index"]
        return index < len(selected) and record["pronunciation"] == selected[index]
    return False


def _payload_digest(payload: Mapping[str, object]) -> str:
    provenance_payload = {
        "source_registry": payload["source_registry"],
        "records": payload["records"],
    }
    return hashlib.sha256(_canonical_json(provenance_payload)).hexdigest()


def _validate_payload(
    payload: object, *, canonical_bytes: bytes | None = None
) -> dict[str, object]:
    if not isinstance(payload, dict):
        raise ProvenanceIntegrityError("invalid provenance sidecar object")
    if payload.get("format") != FORMAT:
        raise ProvenanceIntegrityError("invalid provenance sidecar format")
    schema = payload.get("schema")
    if type(schema) is not int:
        raise ProvenanceIntegrityError("invalid provenance schema number")
    if schema != SCHEMA:
        raise UnsupportedProvenanceVersionError(f"unsupported provenance schema: {schema}")
    if set(payload) != _TOP_LEVEL_KEYS:
        raise ProvenanceIntegrityError("invalid provenance sidecar top-level fields")
    for field in ("asset_sha256", "provenance_sha256"):
        value = payload.get(field)
        if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
            raise ProvenanceIntegrityError(f"invalid {field}")
    try:
        registry = _validate_source_registry(payload.get("source_registry"))
    except (TypeError, ValueError) as exc:
        raise ProvenanceIntegrityError(str(exc)) from exc
    records_value = payload.get("records")
    if not isinstance(records_value, list):
        raise ProvenanceIntegrityError("records must be an array")
    records: list[dict[str, object]] = []
    identities: set[str] = set()
    for raw in records_value:
        if not isinstance(raw, dict) or set(raw) != _RECORD_FIELDS:
            raise ProvenanceIntegrityError("record has invalid fields")
        try:
            normalized = _normalize_record(raw)
        except (TypeError, ValueError) as exc:
            raise ProvenanceIntegrityError(str(exc)) from exc
        if raw != normalized:
            raise ProvenanceIntegrityError("record is not in canonical normalized form")
        identity = str(normalized["identity"])
        if identity in identities:
            raise ProvenanceIntegrityError(f"duplicate provenance identity: {identity}")
        identities.add(identity)
        if any(source_id not in registry for source_id in normalized["source_ids"]):
            raise ProvenanceIntegrityError(f"record {identity} references an unknown source")
        records.append(normalized)
    if [record["identity"] for record in records] != sorted(identities):
        raise ProvenanceIntegrityError("records are not sorted by identity")
    normalized_payload = {
        "format": FORMAT,
        "schema": SCHEMA,
        "asset_sha256": payload["asset_sha256"],
        "provenance_sha256": payload["provenance_sha256"],
        "source_registry": registry,
        "records": records,
    }
    if payload != normalized_payload:
        raise ProvenanceIntegrityError("sidecar is not in canonical normalized form")
    if payload["provenance_sha256"] != _payload_digest(payload):
        raise ProvenanceIntegrityError("provenance sidecar digest mismatch")
    if canonical_bytes is not None and canonical_bytes != _canonical_json(payload):
        raise ProvenanceIntegrityError("provenance sidecar bytes are not canonical JSON")
    return payload


@dataclass(frozen=True, slots=True)
class ProvenanceSidecar:
    """Validated sidecar index bound to one exact G2Lex asset."""

    asset_sha256: str
    provenance_sha256: str
    _source_registry: Mapping[str, Mapping[str, object]]
    _records: Mapping[str, Mapping[str, object]]
    path: Path | None = None
    _bytes: bytes = b""

    @property
    def records(self) -> tuple[Mapping[str, object], ...]:
        return tuple(deepcopy(self._records[key]) for key in sorted(self._records))

    @property
    def serialized_bytes(self) -> bytes:
        """Return the canonical serialized sidecar representation."""
        return self._bytes

    @property
    def source_registry(self) -> Mapping[str, Mapping[str, object]]:
        """Return a defensive copy of the source registry."""
        return deepcopy(self._source_registry)

    def get(
        self,
        word: str,
        pronunciation: str,
        *,
        selector: str | None = None,
        variant_index: int = 0,
    ) -> Mapping[str, object] | None:
        """Return the record for an exact occurrence, or None when none is recorded."""
        identity = variant_identity(
            word, pronunciation, selector=selector, variant_index=variant_index
        )
        record = self._records.get(identity)
        if record is None:
            return None
        if (
            record["word"] != word
            or record["selector"] != selector
            or record["variant_index"] != variant_index
            or record["pronunciation"] != pronunciation
        ):
            raise ProvenanceIntegrityError("record identity index does not match its contents")
        return deepcopy(record)

    def write(self, output: str | Path) -> Path:
        """Write the validated canonical sidecar bytes to another path."""
        destination = Path(output)
        _atomic_write(destination, self._bytes)
        return destination


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def _sidecar_from_payload(
    payload: dict[str, object], *, path: Path | None, raw: bytes
) -> ProvenanceSidecar:
    normalized = _validate_payload(payload, canonical_bytes=raw)
    records = {str(record["identity"]): record for record in normalized["records"]}
    return ProvenanceSidecar(
        str(normalized["asset_sha256"]),
        str(normalized["provenance_sha256"]),
        normalized["source_registry"],
        records,
        path,
        raw,
    )


def _parse_sidecar(raw: bytes, *, path: Path | None = None) -> ProvenanceSidecar:
    try:
        payload = json.loads(raw.decode("utf-8"), object_pairs_hook=_without_duplicate_json_keys)
    except ProvenanceError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProvenanceIntegrityError("invalid provenance sidecar JSON") from exc
    return _sidecar_from_payload(payload, path=path, raw=raw)


def build_provenance_sidecar(
    asset: str | Path | bytes | bytearray | memoryview,
    records: Iterable[VariantProvenance | Mapping[str, object]],
    *,
    source_registry: Mapping[str, Mapping[str, object]] | None = None,
    output: str | Path | None = None,
) -> ProvenanceSidecar:
    """Build a deterministic sidecar, validating every occurrence against the asset."""
    asset_sha256 = _asset_sha256(asset)
    registry = _validate_source_registry(source_registry or {})
    normalized_records = [_normalize_record(record) for record in records]
    normalized_records.sort(key=lambda item: str(item["identity"]))
    identities = [str(record["identity"]) for record in normalized_records]
    if len(identities) != len(set(identities)):
        raise ValueError("duplicate provenance variant identity")
    for record in normalized_records:
        unknown_sources = set(record["source_ids"]) - set(registry)
        if unknown_sources:
            raise ValueError(f"record references unknown sources: {sorted(unknown_sources)!r}")
    lexicon, owned = _open_asset(asset)
    try:
        for record in normalized_records:
            if not _record_matches_asset(record, lexicon):
                raise ValueError(
                    "provenance record does not match the asset occurrence "
                    f"{record['word']!r}/{record['selector']!r}/{record['variant_index']}"
                )
    finally:
        if owned:
            lexicon.close()
    payload: dict[str, object] = {
        "format": FORMAT,
        "schema": SCHEMA,
        "asset_sha256": asset_sha256,
        "provenance_sha256": "",
        "source_registry": registry,
        "records": normalized_records,
    }
    payload["provenance_sha256"] = _payload_digest(payload)
    raw = _canonical_json(payload)
    path = Path(output) if output is not None else None
    if path is not None:
        _atomic_write(path, raw)
    return _sidecar_from_payload(payload, path=path, raw=raw)


def open_provenance_sidecar(
    asset: str | Path | bytes | bytearray | memoryview,
    sidecar: str | Path | None = None,
) -> ProvenanceSidecar:
    """Open and verify a sidecar explicitly, without changing ordinary asset reads."""
    if sidecar is None:
        if not isinstance(asset, (str, Path)):
            raise TypeError("sidecar path is required when asset is bytes-like")
        sidecar_path = default_sidecar_path(asset)
    else:
        sidecar_path = Path(sidecar)
    try:
        raw = sidecar_path.read_bytes()
    except FileNotFoundError as exc:
        raise ProvenanceUnavailableError(f"provenance sidecar not found: {sidecar_path}") from exc
    opened = _parse_sidecar(raw, path=sidecar_path)
    actual_asset_sha256 = _asset_sha256(asset)
    if opened.asset_sha256 != actual_asset_sha256:
        raise ProvenanceAssetMismatchError(
            f"sidecar asset digest {opened.asset_sha256} does not match {actual_asset_sha256}"
        )
    return opened


def compare_provenance(left: ProvenanceSidecar, right: ProvenanceSidecar) -> dict[str, object]:
    """Compare provenance identity independently of pronunciation-content equality."""
    return {
        "same_provenance": left.provenance_sha256 == right.provenance_sha256,
        "left_provenance_sha256": left.provenance_sha256,
        "right_provenance_sha256": right.provenance_sha256,
        "left_asset_sha256": left.asset_sha256,
        "right_asset_sha256": right.asset_sha256,
    }


def rebind_provenance_sidecar(
    sidecar: ProvenanceSidecar,
    asset: str | Path | bytes | bytearray | memoryview,
    *,
    output: str | Path | None = None,
) -> ProvenanceSidecar:
    """Explicitly bind existing records to rebuilt asset bytes after validating them."""
    records = [dict(record) for record in sidecar.records]
    return build_provenance_sidecar(
        asset,
        records,
        source_registry=sidecar.source_registry,
        output=output,
    )


def _asset_view_for_mapping(mapping: object) -> memoryview | None:
    container = getattr(mapping, "_container", None)
    view = getattr(container, "_view", None)
    return view


def _asset_sha256_for_mapping(mapping: object) -> str | None:
    view = _asset_view_for_mapping(mapping)
    return hashlib.sha256(view).hexdigest() if view is not None else None


def _verified_sidecar(mapping: object, sidecar: object) -> ProvenanceSidecar:
    if sidecar is None:
        raise ProvenanceUnavailableError("provenance sidecar was not supplied")
    asset_sha256 = _asset_sha256_for_mapping(mapping)
    if isinstance(sidecar, ProvenanceSidecar):
        if asset_sha256 is not None and sidecar.asset_sha256 != asset_sha256:
            raise ProvenanceAssetMismatchError("sidecar is bound to different asset bytes")
        return sidecar
    if isinstance(sidecar, (str, Path)):
        asset_view = _asset_view_for_mapping(mapping)
        if asset_view is None:
            raise TypeError("a sidecar path needs a directly opened G2Lex asset mapping")
        return open_provenance_sidecar(asset_view, sidecar)
    raise TypeError("sidecar must be a ProvenanceSidecar or sidecar path")


def lookup_provenance(
    mapping: Mapping[str, object],
    word: str,
    *,
    sidecar: ProvenanceSidecar | str | Path | Mapping[str, object] | None = None,
    selector: str | None = None,
    variant_index: int = 0,
    default_tag: str = "DEFAULT",
) -> Mapping[str, object] | None:
    """Look up provenance for the exact value selected by a G2Lex mapping."""
    if type(variant_index) is not int or variant_index < 0:
        raise ValueError("variant_index must be a non-negative integer")
    from .layers import CaseAliasMapping, LayeredLexicon

    if isinstance(mapping, CaseAliasMapping):
        owner = word if word in mapping.raw else mapping._alias_owner(word)
        if owner is None:
            return None
        return lookup_provenance(
            mapping.raw,
            owner,
            sidecar=sidecar,
            selector=selector,
            variant_index=variant_index,
            default_tag=default_tag,
        )
    if isinstance(mapping, LayeredLexicon):
        hit = mapping.get_hit(word)
        if hit is None:
            return None
        layer = mapping.layers[hit.index]
        selected_sidecar = sidecar
        if isinstance(sidecar, Mapping):
            selected_sidecar = sidecar.get(layer.name)
        return lookup_provenance(
            layer.lexicon,
            word,
            sidecar=selected_sidecar,
            selector=selector,
            variant_index=variant_index,
            default_tag=default_tag,
        )

    provenance = _verified_sidecar(mapping, sidecar)
    value = mapping.get(word)
    if value is None or value is WORD_ONLY:
        return None
    if isinstance(value, TaggedValue):
        if selector is not None and selector in value:
            resolved_selector = selector
        elif default_tag in value:
            resolved_selector = default_tag
        else:
            return None
        selected = value[resolved_selector]
    else:
        resolved_selector = None
        selected = value
    if selected is None or selected is WORD_ONLY:
        return None
    if isinstance(selected, str):
        if variant_index != 0:
            return None
        pronunciation = selected
    elif isinstance(selected, tuple):
        if variant_index >= len(selected):
            return None
        pronunciation = selected[variant_index]
    else:
        return None
    return provenance.get(
        word,
        pronunciation,
        selector=resolved_selector,
        variant_index=variant_index,
    )


def _evidence_fields(record: Mapping[str, object]) -> dict[str, object]:
    return {
        "encoding": record["encoding"],
        "source_ids": record["source_ids"],
        "original": record["original"],
        "method": record["method"],
        "transform": record["transform"],
        "derivation": record["derivation"],
        "uncertainty": record["uncertainty"],
        "review": record["review"],
    }


def _combine_remapped_records(records: list[dict[str, object]]) -> dict[str, object]:
    if len(records) == 1:
        return records[0]
    first = records[0]
    sources = sorted({source_id for item in records for source_id in item["source_ids"]})
    evidence: dict[bytes, dict[str, object]] = {}
    for item in records:
        evidence_bytes = _canonical_json(_evidence_fields(item), newline=False)
        evidence[evidence_bytes] = _evidence_fields(item)
    evidence_items = [evidence[key] for key in sorted(evidence)]
    fields_equal = all(item == records[0] for item in records[1:])
    if fields_equal:
        return {**first, "source_ids": sources}
    methods = {str(item["method"]) for item in records}
    encodings = {item["encoding"] for item in records}
    originals = {_canonical_json(item["original"], newline=False) for item in records}
    transforms = {_canonical_json(item["transform"], newline=False) for item in records}
    reviews = [item["review"] for item in records]
    review_values = {_canonical_json(item, newline=False) for item in reviews}
    return {
        **first,
        "source_ids": sources,
        "encoding": first["encoding"] if len(encodings) == 1 else None,
        "original": first["original"] if len(originals) == 1 else None,
        "method": first["method"] if len(methods) == 1 else "unknown",
        "transform": first["transform"] if len(transforms) == 1 else None,
        "derivation": {"kind": "g2lex.provenance.merge", "evidence": evidence_items},
        "uncertainty": first["uncertainty"]
        if all(item["uncertainty"] == records[0]["uncertainty"] for item in records[1:])
        else None,
        "review": first["review"]
        if len(review_values) == 1
        else {"status": "unknown", "record": None},
    }


def remap_provenance_records(
    records: Iterable[Mapping[str, object]],
    remapping: Mapping[str, Mapping[str, object]],
) -> tuple[dict[str, object], ...]:
    """Apply explicit old-identity to new-occurrence mappings and merge collisions.

    This is the producer boundary for normalization, variant reordering, selector
    assignment and deduplication. No word-only or pronunciation-only inference is
    performed. Multiple old occurrences may target one new occurrence; their
    sources are unioned and differing evidence is retained under ``derivation``.
    """
    normalized = [_normalize_record(record) for record in records]
    old_identities = {str(record["identity"]) for record in normalized}
    if set(remapping) != old_identities:
        missing = sorted(old_identities - set(remapping))
        extra = sorted(set(remapping) - old_identities)
        raise ValueError(f"remapping must cover every identity; missing={missing}, extra={extra}")
    grouped: dict[str, list[dict[str, object]]] = {}
    for record in normalized:
        target = remapping[str(record["identity"])]
        if not isinstance(target, Mapping) or set(target) != {
            "word",
            "selector",
            "variant_index",
            "pronunciation",
        }:
            raise ValueError("remapping targets need word, selector, variant_index, pronunciation")
        word = target["word"]
        selector = target["selector"]
        index = target["variant_index"]
        pronunciation = target["pronunciation"]
        identity = variant_identity(word, pronunciation, selector=selector, variant_index=index)
        grouped.setdefault(identity, []).append(
            {
                **record,
                "word": word,
                "selector": selector,
                "variant_index": index,
                "pronunciation": pronunciation,
                "identity": identity,
            }
        )
    output = []
    for identity in sorted(grouped):
        merged = _combine_remapped_records(grouped[identity])
        output.append(_normalize_record(merged))
    return tuple(output)


def merge_provenance_sidecars(
    sidecars: Iterable[ProvenanceSidecar],
    asset: str | Path | bytes | bytearray | memoryview,
    *,
    remapping: Mapping[str, Mapping[str, object]] | None = None,
    output: str | Path | None = None,
) -> ProvenanceSidecar:
    """Merge sidecar evidence onto an asset, requiring explicit changed identities."""
    sidecar_list = tuple(sidecars)
    registry: dict[str, Mapping[str, object]] = {}
    records: list[Mapping[str, object]] = []
    for sidecar in sidecar_list:
        for source_id, source in sidecar.source_registry.items():
            previous = registry.get(source_id)
            if previous is not None and dict(previous) != dict(source):
                raise ValueError(f"conflicting source registry entry: {source_id!r}")
            registry[source_id] = source
        records.extend(sidecar.records)
    if remapping is None:
        remapping = {
            str(record["identity"]): {
                "word": record["word"],
                "selector": record["selector"],
                "variant_index": record["variant_index"],
                "pronunciation": record["pronunciation"],
            }
            for record in records
        }
    remapped = remap_provenance_records(records, remapping)
    return build_provenance_sidecar(
        asset,
        remapped,
        source_registry=registry,
        output=output,
    )


def export_provenance_sidecar(sidecar: ProvenanceSidecar, output: str | Path) -> Path:
    """Export canonical sidecar bytes without altering pronunciation values."""
    return sidecar.write(output)


def import_provenance_sidecar(
    asset: str | Path | bytes | bytearray | memoryview,
    source: str | Path,
) -> ProvenanceSidecar:
    """Import and verify sidecar bytes against the exact associated asset."""
    return open_provenance_sidecar(asset, source)
