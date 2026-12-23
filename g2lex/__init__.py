"""G2Lex compiled pronunciation lexicons for Python."""

from __future__ import annotations

from ._version import __version__
from .io import LexiconFormatError, parse_typed_bytes, read_typed_lexicon
from .layers import CaseAliasMapping, LayeredLexicon, LayerHit, LexiconLayer
from .lexicon import Lexicon, LexiconRecord, open, open_bytes, open_traversable
from .model import SourceInfo, TypedLexiconData
from .operations import export_file, inspect_file, pack_file, verify_file
from .provenance import (
    ProvenanceAssetMismatchError,
    ProvenanceError,
    ProvenanceIntegrityError,
    ProvenanceSidecar,
    ProvenanceUnavailableError,
    UnsupportedProvenanceVersionError,
    VariantProvenance,
    build_provenance_sidecar,
    compare_provenance,
    default_sidecar_path,
    export_provenance_sidecar,
    import_provenance_sidecar,
    lookup_provenance,
    merge_provenance_sidecars,
    open_provenance_sidecar,
    rebind_provenance_sidecar,
    remap_provenance_records,
    variant_identity,
)
from .value import (
    WORD_ONLY,
    LexiconValue,
    TaggedValue,
    first_pronunciation,
    logical_sha256,
    pronunciation_variants,
)
from .verify_exact import compare

__all__ = [
    "WORD_ONLY",
    "CaseAliasMapping",
    "LayerHit",
    "LayeredLexicon",
    "Lexicon",
    "LexiconFormatError",
    "LexiconLayer",
    "LexiconRecord",
    "LexiconValue",
    "ProvenanceAssetMismatchError",
    "ProvenanceError",
    "ProvenanceIntegrityError",
    "ProvenanceSidecar",
    "ProvenanceUnavailableError",
    "SourceInfo",
    "TaggedValue",
    "TypedLexiconData",
    "UnsupportedProvenanceVersionError",
    "VariantProvenance",
    "__version__",
    "build_provenance_sidecar",
    "compare",
    "compare_provenance",
    "default_sidecar_path",
    "export_file",
    "export_provenance_sidecar",
    "first_pronunciation",
    "import_provenance_sidecar",
    "inspect_file",
    "logical_sha256",
    "lookup_provenance",
    "merge_provenance_sidecars",
    "open",
    "open_bytes",
    "open_provenance_sidecar",
    "open_traversable",
    "pack_file",
    "parse_typed_bytes",
    "pronunciation_variants",
    "read_typed_lexicon",
    "rebind_provenance_sidecar",
    "remap_provenance_records",
    "variant_identity",
    "verify_file",
]
