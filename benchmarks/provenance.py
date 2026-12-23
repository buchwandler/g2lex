"""Reproducible measurements for optional provenance sidecar overhead.

Run from the repository root with::

    python -m benchmarks.provenance --entries 1000 --lookups 1000 --samples 5
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import tempfile
import time
import tracemalloc
from pathlib import Path

from g2lex.format import pack_typed
from g2lex.lexicon import open_lexicon
from g2lex.provenance import (
    VariantProvenance,
    build_provenance_sidecar,
    open_provenance_sidecar,
)


def run(entries_count: int, lookups: int, samples: int) -> dict[str, object]:
    entries = {f"word-{index:08d}": f"P R AH0 N {index:08d}" for index in range(entries_count)}
    records = [
        VariantProvenance(word, pronunciation, method="generated")
        for word, pronunciation in entries.items()
    ]
    asset_bytes = pack_typed(entries)
    with tempfile.TemporaryDirectory(prefix="g2lex-provenance-") as temporary:
        root = Path(temporary)
        asset_path = root / "fixture.g2lex"
        sidecar_path = root / "fixture.g2lex.provenance.json"
        asset_path.write_bytes(asset_bytes)
        build_provenance_sidecar(asset_path, records, output=sidecar_path)
        selected = [f"word-{index % entries_count:08d}" for index in range(lookups)]

        open_times: list[float] = []
        for _ in range(samples):
            started = time.perf_counter()
            open_provenance_sidecar(asset_path, sidecar_path)
            open_times.append(time.perf_counter() - started)
        tracemalloc.start()
        measured_sidecar = open_provenance_sidecar(asset_path, sidecar_path)
        _current, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        with open_lexicon(asset_path) as lexicon:
            value_times: list[float] = []
            provenance_times: list[float] = []
            for _ in range(samples):
                started = time.perf_counter()
                for word in selected:
                    lexicon.get(word)
                value_times.append(time.perf_counter() - started)
                started = time.perf_counter()
                for word in selected:
                    lexicon.lookup_provenance(word, sidecar=measured_sidecar)
                provenance_times.append(time.perf_counter() - started)

        return {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "entries": entries_count,
            "lookups_per_sample": lookups,
            "samples": samples,
            "asset_bytes": len(asset_bytes),
            "sidecar_bytes": sidecar_path.stat().st_size,
            "sidecar_open_seconds_median": statistics.median(open_times),
            "sidecar_open_peak_tracemalloc_bytes": peak_bytes,
            "value_lookup_seconds_median": statistics.median(value_times),
            "provenance_lookup_seconds_median": statistics.median(provenance_times),
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entries", type=int, default=1000)
    parser.add_argument("--lookups", type=int, default=1000)
    parser.add_argument("--samples", type=int, default=5)
    args = parser.parse_args()
    if args.entries <= 0 or args.lookups <= 0 or args.samples <= 0:
        parser.error("entries, lookups and samples must be positive")
    print(json.dumps(run(args.entries, args.lookups, args.samples), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
