#!/usr/bin/env python3
"""Number-changed variants of every base item (UGMathBench-style EAcc).

For each base item two variants are generated with the same operation, the same shape and the
same property class (``calc_gold.classify``): a singular matrix stays singular, integer
eigenvalues stay integer, the solution type (unique / none / infinite) and diagonalizability are
preserved, and so on. Gold answers are recomputed with sympy (``calc_gold.gold_answer``).

Usage::

    python tutor/evaluation/calc/variants.py [--seed 20261125] [--n 2]

Reads ``data/items.jsonl`` and writes ``data/variants.jsonl``.
"""
from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from build_dataset import DATA_DIR, read_jsonl, write_jsonl  # noqa: E402
from calc_gen import generate_matching  # noqa: E402
from calc_gold import classify, gold_answer, problem_size, size_bucket, tags_from_props  # noqa: E402

N_VARIANTS = 2
# params that describe the presentation rather than the numbers; a variant keeps them
_KEEP_PARAMS = ("unknowns",)


def make_variants(item: dict, seed: int, n: int = N_VARIANTS) -> list[dict]:
    rng = random.Random(f"{seed}:{item['id']}")
    base = item["gold_problem"]
    props = item["props"]
    made: list[dict] = []
    for k in range(1, n + 1):
        problem = generate_matching(item["operation"], props, rng, avoid=[base] + made, tries=200)
        for key in _KEEP_PARAMS:
            if key in (base.get("params") or {}):
                problem.setdefault("params", {})[key] = base["params"][key]
        got = classify(problem)
        if got != props:  # generate_matching already checks this; keep the invariant explicit
            raise AssertionError(f"variant of {item['id']} changed class: {props} -> {got}")
        made.append(problem)
    out = []
    for k, problem in enumerate(made, start=1):
        out.append({
            "id": f"{item['id']}-v{k}",
            "base_id": item["id"],
            "variant": k,
            "source": item["source"],
            "section": item["section"],
            "operation": item["operation"],
            "size": problem_size(problem),
            "size_bucket": size_bucket(problem),
            "props": props,
            "tags": tags_from_props(item["operation"], props),
            "gold_problem": problem,
            "gold_answer": gold_answer(problem),
        })
    return out


def build_variants(items: list[dict], seed: int, n: int = N_VARIANTS) -> list[dict]:
    out: list[dict] = []
    for it in items:
        out.extend(make_variants(it, seed, n))
    return out


def as_instance(item: dict) -> dict:
    """A base item seen as variant 0 (same fields as a variant record)."""
    inst = {k: v for k, v in item.items() if k not in ("textbook_answer_raw",)}
    inst.setdefault("base_id", item["id"])
    inst.setdefault("variant", 0)
    return inst


def load_instances(data_dir: Path = DATA_DIR) -> list[dict]:
    """Base items (variant 0) followed by their variants, grouped by base item."""
    items = read_jsonl(data_dir / "items.jsonl")
    vpath = data_dir / "variants.jsonl"
    variants = read_jsonl(vpath) if vpath.exists() else []
    by_base: dict[str, list[dict]] = {}
    for v in variants:
        by_base.setdefault(v["base_id"], []).append(v)
    out = []
    for it in items:
        out.append(as_instance(it))
        out.extend(sorted(by_base.get(it["id"], []), key=lambda v: v["variant"]))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, default=20261125)
    ap.add_argument("--n", type=int, default=N_VARIANTS)
    ap.add_argument("--data", type=Path, default=DATA_DIR)
    args = ap.parse_args(argv)
    items = read_jsonl(args.data / "items.jsonl")
    variants = build_variants(items, args.seed, args.n)
    write_jsonl(args.data / "variants.jsonl", variants)
    print(f"wrote {len(variants)} variants for {len(items)} base items to {args.data / 'variants.jsonl'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
