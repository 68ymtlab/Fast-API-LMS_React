# Calculation evaluation (tutor_v2, evaluation step 1)

Measures, before more of the tutor is built, whether the local Qwen models can

- (a) solve textbook linear-algebra computations directly, and
- (b) extract a student's question into an `ExtractedProblem` accurately enough that sympy
  computes the answer ("parse-then-compute"),

and at what latency. Design: `tutor_design_v2.md` sections 5 and 14.2; research plan:
「自前のQwenで確かめる評価計画」.

## Files

| file | role |
|---|---|
| `build_dataset.py` | finds the computational examples of the textbook (例題・例 with a concrete matrix / system / vectors), parses the LaTeX into a gold problem, computes the gold answer with sympy (`calc_gold.py`, independent of `calc.engine`), cross-checks it with the textbook's worked answer, then fills every operation with generated items of controlled properties → `data/items.jsonl`, `data/dataset_stats.json` |
| `variants.py` | 2 number-changed variants per base item, same operation, shape and property class (singular stays singular, integer eigenvalues stay integer, solution type, diagonalizability, rank, …) → `data/variants.jsonl` |
| `formats.py` | renders a question in 3 input formats: `latex`, `ja_plain`, `messy` (deterministic with `--seed`) → `data/questions.jsonl` for inspection |
| `compare.py` | answer comparison (scalars, exact matrices, eigenvalue multisets, eigenspace span equality, solution-set equality, P⁻¹AP = D), the `最終答え:` parser, extraction exact match with error types, "numbers not in the reference values" |
| `run_calc_eval.py` | the runner (methods below), metrics and `summary.md` |
| `calc_gold.py`, `calc_gen.py`, `calc_latex.py`, `calc_llm.py`, `calc_sandbox.py` | helpers: sympy gold + property classes, generators, LaTeX parsing, prompts / streamed LLM calls, TIR sandbox |

The modules are imported flat (this folder is put on `sys.path`; there is no `__init__.py`, so the
name never shadows the `calc` package in `tutor/core`).

**The textbook is private.** Only `data/` (generated, git-ignored through `data/.gitignore`, which the
scripts create) may contain problem text taken from it. The scripts contain locators (section numbers,
LaTeX shapes), never textbook sentences. Do not commit anything from `data/`.

All commands run from the repository root:

```sh
PY="uv run -q --python 3.12 --with-requirements tutor/requirements.txt python"
```

## 1. Build the dataset

```sh
$PY tutor/evaluation/calc/build_dataset.py      # --textbook PATH (or CALC_EVAL_TEXTBOOK), --seed
$PY tutor/evaluation/calc/variants.py           # 2 variants per base item
$PY tutor/evaluation/calc/formats.py            # optional: write every rendered question for review
```

`dataset_stats.json` lists items per operation / size / source, the textbook cross-check
(`agree` / `not_comparable` with a note / `disagree`) and any locator that no longer matches the
textbook. Targets per operation are `TARGETS` in `build_dataset.py` (174 base items; 3 versions × 3
formats = 1566 questions per model × method).

Property tags (`props`) per operation: det `singular`; inverse `invertible`; solve `solution_type`
(unique / none / infinite); rank, rref `rank`, `full_rank`; independence `independent`;
eigen, diagonalize, power `eig_class` (int / rational / irrational / complex), `repeated`,
`diagonalizable` (+ `n` for power); inner `orthogonal`; cross `parallel`; norm `integer_norm`;
`shape` always.

## 2. Dry run (no LLM)

```sh
$PY tutor/evaluation/calc/run_calc_eval.py --dry-run --workers 4
```

Direct methods get the gold answer as a `最終答え:` line, `tir` runs oracle sympy code in the sandbox,
parse methods feed the gold problem to `calc.engine.compute` (skipped with a message when the engine is
not importable). Everything should be 100 %; anything lower is a bug in the pipeline or the engine.

## 3. Real evaluation

```sh
# smoke test first (5 base items, no variants)
$PY tutor/evaluation/calc/run_calc_eval.py --methods direct_nothink --limit 5 --no-variants

# full comparison (27B and 9B; model names as registered at the gateway)
$PY tutor/evaluation/calc/run_calc_eval.py \
  --models Qwen/Qwen3.8-27B-FP8,<9B model name> \
  --methods direct_nothink,direct_think,tir,parse_compute,parse_compute_vote3 \
  --think-budget 8192 --workers 2

# continue an interrupted run (the latest one, or --out DIR)
$PY tutor/evaluation/calc/run_calc_eval.py --resume [--out tutor/evaluation/calc/data/results/<run>] ...same flags...
```

The endpoint and token come from `tutor/.env` (`ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN`; loaded
only when not already set) through `deeprag_search.make_llm_client`; the default model is
`LLM_MODEL`. Nothing is printed or stored about the token. All LLM calls are streamed.

| method | what happens |
|---|---|
| `direct_nothink` | the model answers (thinking off), last line `最終答え: {json}` in the per-operation format |
| `direct_think` | same with `enable_thinking: true`; `--think-budget` tokens are added to `max_tokens` (vLLM has no hard thinking budget; run twice with 2048 and 8192 for the plan's "budget 2k and 8k") |
| `tir` | the model writes sympy code; it runs in a subprocess (`python -I -B`, empty temp dir, minimal env, `--tir-timeout` s, CPU rlimit; network denied by `sandbox-exec` on macOS or `unshare -rn` on Linux, socket module disabled in every case). Only the printed `最終答え:` counts |
| `parse_compute` | `calc.extract_llm.extract_problem(votes=1)` → `calc.engine.compute` |
| `parse_compute_vote3` | `extract_problem(votes=3)` → `calc.extract_check.vote` → `compute`; a split vote / `needs_confirmation` is counted as *not answered* (the tutor would ask the student) |

Other flags: `--answer-tokens` (max_tokens for the answer / code, default 4096; `finish_reason=length` is recorded), `--formats latex,ja_plain,messy`, `--limit N` (base items, balanced over operations with
`--seed`), `--ops det,eigen`, `--source textbook|generated`, `--ids`, `--no-variants`, `--workers N`
(per-call latency is still measured per call, but parallel requests can raise it), `--out DIR`.

### Output

`data/results/<timestamp>/`: `run_config.json` (no secrets), `results.jsonl` (one line per
model × method × format × instance: question, parsed final answer, correctness and reason, extraction
and its error type, engine answer, unsupported numbers, call and item latency), `summary.json`,
`summary.md`.

### Metrics

- **acc**: final answer correct (compare.py).
- **EAcc**: share of (base item, format) groups whose base and both variants are correct.
- **extract exact** (parse methods): operation and objects identical to the gold problem; errors are
  typed `operation`, `size`, `transpose`, `sign`, `transcription`, `missing`, `invalid`.
- **confirm** (vote3): share that would ask the student; **silent extract err**: wrong extraction that
  passed without confirmation (plan: ≤ 0.5 %); **acc_if_confirmed** in `summary.json`.
- **unsupported vals**: parse methods — numbers in the engine's answer text not in its
  `allowed_values` (must be 0); direct / tir — numbers in the uniquely determined part of the final
  answer (scalars, matrices, eigenvalues, D, a unique solution; not freely scaled eigenvectors / bases /
  P) that are neither gold values nor input entries. Signs are ignored; 0 and 1 are always allowed.
- **latency**: p50 / p95 per LLM call and per item (all calls + sandbox / engine).
- Breakdowns by operation, size (2 / 3 / 4), format and source.

### Pass thresholds (design 14.2, initial values)

| metric | threshold |
|---|---|
| final answer accuracy (adopted route) | ≥ 99 % |
| values not in sympy in the answer | ≤ 1 % |
| latency p95 | ≤ 10 s |

`summary.md` marks each model × method with `pass` when all three hold (p95 per item). The direct
methods are baselines only, not candidates for production.

## Tests

```sh
$PY -m unittest discover -s tutor/tests          # includes tests/test_calc_eval.py
```
