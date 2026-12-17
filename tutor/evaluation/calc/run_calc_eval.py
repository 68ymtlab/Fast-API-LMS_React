#!/usr/bin/env python3
"""Calculation evaluation runner (tutor_v2 design 14.2, step 1).

Methods
- direct_nothink      : the LLM answers directly (thinking off), last line ``最終答え: {json}``
- direct_think        : same with thinking on (``--think-budget`` tokens added to max_tokens)
- tir                 : the LLM writes sympy code; it runs in a sandboxed subprocess; only stdout counts
- parse_compute       : calc.extract_llm.extract_problem(votes=1) -> calc.engine.compute
- parse_compute_vote3 : extract_problem(votes=3) -> calc.extract_check.vote -> compute
                        (a split vote = "confirm with the student"; counted as not answered)

``--dry-run`` calls no LLM: direct methods get the gold answer as text, tir runs oracle sympy code in
the sandbox, parse methods feed the gold problem to calc.engine (skipped when it is not importable).
It checks the whole pipeline (rendering, parsing, sandbox, engine, comparison, metrics, summary).

Output: ``data/results/<timestamp>/results.jsonl`` (one line per model × method × format × instance),
``summary.md`` and ``summary.json``. ``--resume`` skips the lines already written.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import sys
import threading
import time
import traceback
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
TUTOR_ROOT = HERE.parents[1]
for _p in (HERE, TUTOR_ROOT / "core"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from build_dataset import DATA_DIR, ensure_data_ignored  # noqa: E402
from calc_gold import answer_values, input_values  # noqa: E402
from calc_llm import (  # noqa: E402
    PROMPT_VERSION,
    direct_call,
    extract_code,
    llm_settings,
    load_env_file,
    oracle_direct_text,
    oracle_tir_code,
    tir_call,
)
from calc_sandbox import run_python  # noqa: E402
from compare import (  # noqa: E402
    compare_answer,
    compare_extraction,
    determined_part,
    parse_final_answer,
    unsupported_numbers,
)
from formats import FORMATS, render  # noqa: E402
from variants import load_instances  # noqa: E402

METHODS = ("direct_nothink", "direct_think", "tir", "parse_compute", "parse_compute_vote3")
PARSE_METHODS = ("parse_compute", "parse_compute_vote3")
THRESHOLDS = {"final_answer_acc": 0.99, "unsupported_values_rate": 0.01, "p95_item_s": 10.0}


# ----------------------------------------------------------------------------- engine (lazy)
def load_engine() -> dict | None:
    """calc.engine / calc.extract_llm / calc.extract_check, or None when the engine is missing."""
    try:
        from calc.engine import compute
        from calc.schema import ExtractedProblem
    except Exception:  # noqa: BLE001
        return None
    out: dict[str, Any] = {"compute": compute, "ExtractedProblem": ExtractedProblem}
    try:
        from calc.extract_llm import extract_problem

        out["extract_problem"] = extract_problem
    except Exception:  # noqa: BLE001
        out["extract_problem"] = None
    try:
        from calc.extract_check import vote

        out["vote"] = vote
    except Exception:  # noqa: BLE001
        out["vote"] = None
    return out


# ----------------------------------------------------------------------------- selection
def select_instances(instances: list[dict], *, limit: int | None, seed: int, ops: list[str] | None,
                     source: str | None, ids: list[str] | None, with_variants: bool) -> list[dict]:
    """Pick base items balanced across operations (seeded), then attach their variants."""
    bases = [i for i in instances if i["variant"] == 0]
    if ops:
        bases = [b for b in bases if b["operation"] in ops]
    if source:
        bases = [b for b in bases if b["source"] == source]
    if ids:
        bases = [b for b in bases if b["id"] in ids]
    rng = random.Random(seed)
    by_op: dict[str, list[dict]] = defaultdict(list)
    for b in bases:
        by_op[b["operation"]].append(b)
    for lst in by_op.values():
        rng.shuffle(lst)
    order: list[dict] = []
    op_names = sorted(by_op)
    while any(by_op[o] for o in op_names):
        for o in op_names:
            if by_op[o]:
                order.append(by_op[o].pop(0))
    if limit is not None:
        order = order[:limit]
    keep = {b["id"] for b in order}
    out = [i for i in instances if i["base_id"] in keep and (with_variants or i["variant"] == 0)]
    return out


# ----------------------------------------------------------------------------- one evaluation
class Context:
    def __init__(self, args: argparse.Namespace, engine: dict | None):
        self.args = args
        self.engine = engine
        self.dry = args.dry_run
        self.client = None
        self.extra_body: dict = {}
        self._tir_cache: dict[str, dict] = {}
        self._lock = threading.Lock()

    def ensure_client(self) -> None:
        if self.dry or self.client is not None:
            return
        make_client, _model, extra = llm_settings()
        self.client = make_client()
        self.extra_body = extra


def _round(x: float | None, nd: int = 4) -> float | None:
    return None if x is None else round(x, nd)


def evaluate(ctx: Context, model: str, method: str, fmt: str, inst: dict) -> dict:
    op = inst["operation"]
    gold_problem = inst["gold_problem"]
    gold = inst["gold_answer"]
    question = render(inst, fmt, ctx.args.seed)
    rec: dict[str, Any] = {
        "key": result_key(model, method, fmt, inst["id"]),
        "model": model, "method": method, "format": fmt,
        "item_id": inst["id"], "base_id": inst["base_id"], "variant": inst["variant"],
        "operation": op, "size": inst["size"], "size_bucket": inst["size_bucket"], "source": inst["source"],
        "tags": inst.get("tags", []), "question": question,
        "correct": False, "reason": "", "answered": False, "final_answer": None,
        "call_latencies_ms": [], "item_latency_ms": None, "unsupported_values": [], "error": None,
    }
    t0 = time.perf_counter()
    try:
        if method in ("direct_nothink", "direct_think"):
            _run_direct(ctx, model, method, op, question, gold, gold_problem, rec)
        elif method == "tir":
            _run_tir(ctx, model, op, question, inst, gold, gold_problem, rec)
        elif method in PARSE_METHODS:
            _run_parse(ctx, model, method, op, question, gold, gold_problem, rec)
        else:
            raise ValueError(method)
    except Exception as exc:  # noqa: BLE001
        rec["error"] = f"{type(exc).__name__}: {exc}"
        rec["traceback"] = traceback.format_exc(limit=3)[-1500:]
    rec["item_latency_ms"] = int((time.perf_counter() - t0) * 1000)
    rec["has_unsupported_values"] = bool(rec["unsupported_values"])
    return rec


def _reference_values(gold: dict, gold_problem: dict) -> list[str]:
    return answer_values(gold) + [str(v) for v in input_values(gold_problem)]


def _run_direct(ctx, model, method, op, question, gold, gold_problem, rec) -> None:
    if ctx.dry:
        text = oracle_direct_text(gold)
        rec["call_latencies_ms"].append(0)
    else:
        ctx.ensure_client()
        out = direct_call(ctx.client, model, question, op, think=(method == "direct_think"),
                          think_budget=ctx.args.think_budget, base_extra=ctx.extra_body,
                          answer_tokens=ctx.args.answer_tokens)
        text = out["text"]
        rec["call_latencies_ms"].append(out["latency_ms"])
        rec["ttft_ms"] = out["ttft_ms"]
        rec["finish_reason"] = out["finish_reason"]
        rec["reasoning_chars"] = out["reasoning_chars"]
    rec["raw_output"] = text[-4000:]
    ans = parse_final_answer(text)
    rec["final_answer"] = ans
    rec["answered"] = ans is not None
    if ans is None:
        rec["reason"] = "no final answer" + (" (max_tokens reached)" if rec.get("finish_reason") == "length" else "")
        return
    v = compare_answer(op, gold, ans, gold_problem)
    rec["correct"], rec["reason"] = v.correct, v.reason
    rec["unsupported_values"] = unsupported_numbers(determined_part(op, ans), _reference_values(gold, gold_problem))


def _run_tir(ctx, model, op, question, inst, gold, gold_problem, rec) -> None:
    if ctx.dry:
        code = oracle_tir_code(gold_problem)
        rec["call_latencies_ms"].append(0)
        cache_key = inst["id"]
        with ctx._lock:
            run = ctx._tir_cache.get(cache_key)
        if run is None:
            run = run_python(code, timeout_s=ctx.args.tir_timeout)
            with ctx._lock:
                ctx._tir_cache[cache_key] = run
    else:
        ctx.ensure_client()
        out = tir_call(ctx.client, model, question, op, base_extra=ctx.extra_body, max_tokens=ctx.args.answer_tokens)
        rec["call_latencies_ms"].append(out["latency_ms"])
        rec["ttft_ms"] = out["ttft_ms"]
        rec["finish_reason"] = out["finish_reason"]
        code = extract_code(out["text"])
        rec["raw_output"] = out["text"][-4000:]
        if code is None:
            rec["reason"] = "no code"
            return
        run = run_python(code, timeout_s=ctx.args.tir_timeout)
    rec["tir"] = {k: run[k] for k in ("returncode", "timed_out", "elapsed_ms", "isolation")}
    rec["tir"]["stderr_tail"] = run["stderr"][-500:]
    rec["tir_stdout"] = run["stdout"][-2000:]
    ans = parse_final_answer(run["stdout"]) if "最終答え" in run["stdout"] else None
    rec["final_answer"] = ans
    rec["answered"] = ans is not None
    if ans is None:
        rec["reason"] = "timeout" if run["timed_out"] else "no printed final answer"
        return
    v = compare_answer(op, gold, ans, gold_problem)
    rec["correct"], rec["reason"] = v.correct, v.reason
    rec["unsupported_values"] = unsupported_numbers(determined_part(op, ans), _reference_values(gold, gold_problem))


def _run_parse(ctx, model, method, op, question, gold, gold_problem, rec) -> None:
    eng = ctx.engine
    if eng is None:
        raise RuntimeError("calc.engine is not importable")
    EP = eng["ExtractedProblem"]
    votes = 3 if method == "parse_compute_vote3" else 1
    needs_confirmation = False
    check = None
    if ctx.dry:
        candidates = [EP.model_validate(gold_problem)] * votes
        rec["call_latencies_ms"].extend([0] * votes)
    else:
        if eng.get("extract_problem") is None:
            raise RuntimeError("calc.extract_llm is not importable")
        ctx.ensure_client()
        res = eng["extract_problem"](question, client=ctx.client, model=model, votes=votes, temperature=0.0 if votes == 1 else 0.7)
        candidates = list(res.candidates or [])
        lat = getattr(res, "latency_ms", None)
        if isinstance(lat, (list, tuple)):
            rec["call_latencies_ms"].extend(int(x) for x in lat)
        elif lat is not None:
            # extract_problem reports the total; split evenly across its LLM calls for per-call stats
            n_calls = max(1, votes) if getattr(res, "used_llm", True) else 1
            rec["call_latencies_ms"].extend([int(lat / n_calls)] * n_calls)
        rec["extract_used_llm"] = getattr(res, "used_llm", None)
        rec["extract_errors"] = [str(e) for e in (getattr(res, "errors", None) or [])][:5]
    if votes == 1:
        chosen = candidates[0] if candidates else None
    else:
        if eng.get("vote") is None:
            raise RuntimeError("calc.extract_check is not importable")
        chosen, check = eng["vote"](candidates) if candidates else (None, None)
        needs_confirmation = chosen is None or bool(getattr(check, "needs_confirmation", False))
        rec["vote_check"] = check.model_dump() if check is not None and hasattr(check, "model_dump") else None
    rec["extracted"] = chosen.model_dump() if chosen is not None else None
    rec["candidates_n"] = len(candidates)
    exact, err = compare_extraction(gold_problem, chosen)
    rec["extraction_exact"] = exact
    rec["extraction_error"] = err
    rec["needs_confirmation"] = needs_confirmation
    if chosen is None:
        rec["reason"] = "no extraction"
        return
    t_c = time.perf_counter()
    calc = eng["compute"](chosen)
    rec["compute_ms"] = int((time.perf_counter() - t_c) * 1000)
    structured = dict(calc.structured or {})
    structured.setdefault("special_case", calc.special_case)
    rec["final_answer"] = structured
    rec["special_case"] = calc.special_case
    rec["engine_answer"] = calc.answer[:1000]
    v = compare_answer(op, gold, structured, gold_problem)
    rec["correct_if_answered"] = v.correct
    rec["answered"] = not needs_confirmation
    rec["correct"] = v.correct and not needs_confirmation
    rec["reason"] = ("needs confirmation; " if needs_confirmation else "") + v.reason
    # the engine answer must only contain values from its own allowed_values (design 5.4 / M7)
    rec["unsupported_values"] = unsupported_numbers(calc.answer, list(calc.allowed_values or []))
    rec["silent_extraction_error"] = (not exact) and not needs_confirmation


# ----------------------------------------------------------------------------- metrics
def percentile(values: list[float], q: float) -> float | None:
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    k = (len(vals) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return vals[lo] + (vals[hi] - vals[lo]) * (k - lo)


def metrics(records: list[dict]) -> dict:
    n = len(records)
    if n == 0:
        return {"n": 0}
    correct = sum(1 for r in records if r["correct"])
    # EAcc: per (model, method, format, base item) all instances (base + variants) correct
    groups: dict[tuple, list[bool]] = defaultdict(list)
    for r in records:
        groups[(r["model"], r["method"], r["format"], r["base_id"])].append(r["correct"])
    full = [v for v in groups.values() if len(v) >= 3]
    eacc = (sum(1 for v in full if all(v)) / len(full)) if full else None
    parse = [r for r in records if r["method"] in PARSE_METHODS and "extraction_exact" in r]
    calls = [x for r in records for x in r.get("call_latencies_ms", [])]
    items = [r["item_latency_ms"] for r in records if r.get("item_latency_ms") is not None]
    out = {
        "n": n,
        "acc": correct / n,
        "eacc": eacc,
        "eacc_groups": len(full),
        "answered_rate": sum(1 for r in records if r.get("answered")) / n,
        "unsupported_values_rate": sum(1 for r in records if r.get("unsupported_values")) / n,
        "errors": sum(1 for r in records if r.get("error")),
        "call_p50_ms": percentile(calls, 0.5), "call_p95_ms": percentile(calls, 0.95),
        "item_p50_ms": percentile(items, 0.5), "item_p95_ms": percentile(items, 0.95),
    }
    if parse:
        out["extraction_exact"] = sum(1 for r in parse if r["extraction_exact"]) / len(parse)
        out["confirm_rate"] = sum(1 for r in parse if r.get("needs_confirmation")) / len(parse)
        out["silent_extraction_error_rate"] = sum(1 for r in parse if r.get("silent_extraction_error")) / len(parse)
        out["acc_if_confirmed"] = sum(1 for r in parse if r.get("correct_if_answered")) / len(parse)
        errs = defaultdict(int)
        for r in parse:
            if r.get("extraction_error"):
                errs[r["extraction_error"]] += 1
        out["extraction_errors"] = dict(errs)
    return out


def summarize(records: list[dict]) -> dict:
    by_mm: dict[tuple, list[dict]] = defaultdict(list)
    for r in records:
        by_mm[(r["model"], r["method"])].append(r)
    summary: dict[str, Any] = {"overall": [], "breakdowns": {}}
    for (model, method), rs in sorted(by_mm.items()):
        summary["overall"].append({"model": model, "method": method, **metrics(rs)})
    for dim in ("operation", "size_bucket", "format", "source"):
        rows = []
        groups: dict[tuple, list[dict]] = defaultdict(list)
        for r in records:
            groups[(r["model"], r["method"], r[dim])].append(r)
        for (model, method, val), rs in sorted(groups.items(), key=lambda kv: tuple(str(x) for x in kv[0])):
            rows.append({"model": model, "method": method, dim: val, **metrics(rs)})
        summary["breakdowns"][dim] = rows
    return summary


def _fmt(v: Any, pct: bool = False, ms: bool = False) -> str:
    if v is None:
        return "–"
    if pct:
        return f"{100 * v:.1f}%"
    if ms:
        return f"{v / 1000:.2f}s"
    return str(v)


def summary_markdown(summary: dict, config: dict) -> str:
    lines = [f"# Calculation evaluation summary ({config.get('run_id')})", ""]
    lines.append(f"- dry_run: {config.get('dry_run')}  models: {', '.join(config.get('models', []))}  "
                 f"methods: {', '.join(config.get('methods', []))}  formats: {', '.join(config.get('formats', []))}")
    lines.append(f"- base items: {config.get('n_base_items')}  instances (base + variants): {config.get('n_instances')}  "
                 f"seed: {config.get('seed')}  dataset sha256: {config.get('dataset_sha256', '')[:12]}")
    lines.append(f"- pass thresholds (design 14.2): final answer ≥ {THRESHOLDS['final_answer_acc']:.0%}, "
                 f"values not in sympy ≤ {THRESHOLDS['unsupported_values_rate']:.0%}, p95 ≤ {THRESHOLDS['p95_item_s']:.0f} s")
    if config.get("skipped_methods"):
        lines.append(f"- skipped methods: {config['skipped_methods']}")
    lines += ["", "## Overall", ""]
    head = ("| model | method | n | acc | EAcc | answered | extract exact | confirm | silent extract err | "
            "unsupported vals | call p50 | call p95 | item p50 | item p95 | errors | pass |")
    lines += [head, "|" + "|".join(["---"] * (head.count("|") - 1)) + "|"]
    for r in summary["overall"]:
        ok = (r["acc"] >= THRESHOLDS["final_answer_acc"] and r["unsupported_values_rate"] <= THRESHOLDS["unsupported_values_rate"]
              and (r["item_p95_ms"] or 0) <= THRESHOLDS["p95_item_s"] * 1000)
        lines.append(
            f"| {r['model']} | {r['method']} | {r['n']} | {_fmt(r['acc'], pct=True)} | {_fmt(r['eacc'], pct=True)} | "
            f"{_fmt(r['answered_rate'], pct=True)} | {_fmt(r.get('extraction_exact'), pct=True)} | "
            f"{_fmt(r.get('confirm_rate'), pct=True)} | {_fmt(r.get('silent_extraction_error_rate'), pct=True)} | "
            f"{_fmt(r['unsupported_values_rate'], pct=True)} | {_fmt(r['call_p50_ms'], ms=True)} | {_fmt(r['call_p95_ms'], ms=True)} | "
            f"{_fmt(r['item_p50_ms'], ms=True)} | {_fmt(r['item_p95_ms'], ms=True)} | {r['errors']} | {'yes' if ok else 'no'} |")
    for dim, rows in summary["breakdowns"].items():
        lines += ["", f"## By {dim}", "", f"| model | method | {dim} | n | acc | EAcc | extract exact | unsupported vals | item p95 |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for r in rows:
            lines.append(f"| {r['model']} | {r['method']} | {r[dim]} | {r['n']} | {_fmt(r['acc'], pct=True)} | "
                         f"{_fmt(r['eacc'], pct=True)} | {_fmt(r.get('extraction_exact'), pct=True)} | "
                         f"{_fmt(r['unsupported_values_rate'], pct=True)} | {_fmt(r['item_p95_ms'], ms=True)} |")
    lines += ["", "Notes: EAcc = share of (base item, format) groups whose base and both variants are correct. "
              "For parse methods, 'unsupported vals' = numbers in the engine answer that are not in its allowed_values "
              "(must be 0); for direct/tir = numbers in the uniquely determined part of the final answer (eigenvalues, D, a unique "
              "solution, scalars, matrices; not freely scaled eigenvectors / bases / P) that are neither gold values nor input entries. "
              "parse_compute_vote3 counts a split vote (confirmation needed) as not answered; 'confirm' is that rate.", ""]
    return "\n".join(lines)


# ----------------------------------------------------------------------------- io
def result_key(model: str, method: str, fmt: str, inst_id: str) -> str:
    return f"{model}|{method}|{fmt}|{inst_id}"


def read_results(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # a line cut by an interrupted run; it is re-run on --resume
    return out


def _sha256(path: Path) -> str:
    if not path.exists():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", default="", help="comma-separated model names (default: LLM_MODEL of deeprag_search)")
    ap.add_argument("--methods", default=",".join(METHODS))
    ap.add_argument("--formats", default=",".join(FORMATS))
    ap.add_argument("--limit", type=int, default=None, help="number of base items (balanced over operations)")
    ap.add_argument("--ops", default="", help="only these operations (comma-separated)")
    ap.add_argument("--source", choices=["textbook", "generated"], default=None)
    ap.add_argument("--ids", default="", help="only these base item ids (comma-separated)")
    ap.add_argument("--no-variants", action="store_true", help="base items only (no EAcc)")
    ap.add_argument("--seed", type=int, default=20261125)
    ap.add_argument("--dry-run", action="store_true", help="no LLM; check the pipeline with gold problems")
    ap.add_argument("--resume", action="store_true", help="continue the run in --out (or the latest run)")
    ap.add_argument("--out", type=Path, default=None, help="run directory (default data/results/<timestamp>)")
    ap.add_argument("--data", type=Path, default=DATA_DIR)
    ap.add_argument("--think-budget", type=int, default=8192, help="extra max_tokens for direct_think")
    ap.add_argument("--answer-tokens", type=int, default=4096, help="max_tokens for the answer / code (thinking budget is added on top)")
    ap.add_argument("--tir-timeout", type=float, default=10.0)
    ap.add_argument("--workers", type=int, default=1, help="parallel requests (latency is measured per call)")
    ap.add_argument("--env-file", type=Path, default=TUTOR_ROOT / ".env")
    ap.add_argument("--quiet", action="store_true")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    methods = [m for m in args.methods.split(",") if m]
    formats = [f for f in args.formats.split(",") if f]
    for m in methods:
        if m not in METHODS:
            raise SystemExit(f"unknown method {m}")
    for f in formats:
        if f not in FORMATS:
            raise SystemExit(f"unknown format {f}")

    if not args.dry_run:
        load_env_file(args.env_file)  # values are never printed
    engine = load_engine()
    skipped = []
    if any(m in PARSE_METHODS for m in methods) and engine is None:
        skipped = [m for m in methods if m in PARSE_METHODS]
        methods = [m for m in methods if m not in PARSE_METHODS]
        print(f"[calc-eval] calc.engine not importable; skipping {skipped}", file=sys.stderr)

    if args.dry_run:
        models = ["dry-run"]
    elif args.models:
        models = [m for m in args.models.split(",") if m]
    else:
        _, default_model, _ = llm_settings()
        models = [default_model]

    results_root = args.data / "results"
    if args.out is None:
        if args.resume:
            runs = sorted(p for p in results_root.glob("*") if (p / "results.jsonl").exists())
            if not runs:
                raise SystemExit("--resume: no previous run found")
            args.out = runs[-1]
        else:
            args.out = results_root / datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir: Path = args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    if args.data.resolve() == DATA_DIR.resolve():
        ensure_data_ignored(DATA_DIR)
    results_path = out_dir / "results.jsonl"
    if results_path.exists() and not args.resume and results_path.stat().st_size > 0:
        raise SystemExit(f"{results_path} exists; pass --resume to continue it or choose another --out")

    instances = load_instances(args.data)
    selected = select_instances(
        instances, limit=args.limit, seed=args.seed, ops=[o for o in args.ops.split(",") if o] or None,
        source=args.source, ids=[i for i in args.ids.split(",") if i] or None, with_variants=not args.no_variants)
    config = {
        "run_id": out_dir.name, "dry_run": args.dry_run, "models": models, "methods": methods, "formats": formats,
        "skipped_methods": skipped, "seed": args.seed, "limit": args.limit,
        "n_base_items": len({i["base_id"] for i in selected}), "n_instances": len(selected),
        "think_budget": args.think_budget, "answer_tokens": args.answer_tokens, "tir_timeout_s": args.tir_timeout, "workers": args.workers,
        "prompt_version": PROMPT_VERSION, "dataset_sha256": _sha256(args.data / "items.jsonl"),
        "variants_sha256": _sha256(args.data / "variants.jsonl"), "started_at": datetime.now().isoformat(timespec="seconds"),
    }
    (out_dir / "run_config.json").write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")

    done = {r["key"] for r in read_results(results_path)} if args.resume else set()
    tasks = [(model, method, fmt, inst) for model in models for method in methods for fmt in formats for inst in selected
             if result_key(model, method, fmt, inst["id"]) not in done]
    if not args.quiet:
        print(f"[calc-eval] {len(tasks)} evaluations to run ({len(done)} already done) -> {out_dir}", file=sys.stderr)

    ctx = Context(args, engine)
    lock = threading.Lock()
    finished = 0
    with results_path.open("a", encoding="utf-8") as f:
        def _write(rec: dict) -> None:
            nonlocal finished
            with lock:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
                finished += 1
                if not args.quiet and (finished % 25 == 0 or finished == len(tasks)):
                    print(f"[calc-eval] {finished}/{len(tasks)}", file=sys.stderr)

        if args.workers <= 1:
            for t in tasks:
                _write(evaluate(ctx, *t))
        else:
            with ThreadPoolExecutor(max_workers=args.workers) as ex:
                futs = [ex.submit(evaluate, ctx, *t) for t in tasks]
                for fut in as_completed(futs):
                    _write(fut.result())

    records = read_results(results_path)
    summary = summarize(records)
    (out_dir / "summary.json").write_text(json.dumps({"config": config, **summary}, ensure_ascii=False, indent=1,
                                                     default=str), encoding="utf-8")
    (out_dir / "summary.md").write_text(summary_markdown(summary, config), encoding="utf-8")
    if not args.quiet:
        for r in summary["overall"]:
            print(f"[calc-eval] {r['model']} {r['method']}: n={r['n']} acc={_fmt(r['acc'], pct=True)} "
                  f"EAcc={_fmt(r['eacc'], pct=True)} unsupported={_fmt(r['unsupported_values_rate'], pct=True)} "
                  f"item_p95={_fmt(r['item_p95_ms'], ms=True)} errors={r['errors']}", file=sys.stderr)
        print(f"[calc-eval] summary: {out_dir / 'summary.md'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
