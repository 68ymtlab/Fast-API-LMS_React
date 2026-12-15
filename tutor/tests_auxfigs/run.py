"""参考図の数値の検査を走らせ、通った図を data/auxfigs/checked.json に記録する（harness.py の説明を参照）。
チューターは、checked.json にあって HTML の中身（sha256）が一致する図だけを出す（core/v2/auxfig.py）。
--dry：checked.json を書きかえない。
--mutate：図ごとの MUTATIONS で図を 1 か所ずつ壊し、テストが落ちることを確かめる（落ちなければ、そのテストは誤りを見逃す）。
--jobs=N：壊して確かめるときの並列の数（既定 4）。"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
DATA = HERE.parent / "data" / "auxfigs"
JOBS = next((int(a.split("=")[1]) for a in sys.argv if a.startswith("--jobs=")), 4)  # 壊して確かめるときの並列の数


def modules(fids: list[str]) -> dict[str, str]:
    out = {}
    for p in sorted(HERE.glob("test_S*.py")):
        fid = p.stem[5:].replace("_", "-")
        if not fids or fid in fids:
            out[fid] = p.stem
    return out


def run_module(name: str) -> tuple[bool, int]:
    suite = unittest.defaultTestLoader.loadTestsFromModule(importlib.import_module(name))
    res = unittest.TextTestRunner(verbosity=1).run(suite)
    return res.wasSuccessful() and res.testsRun > 0, res.testsRun


def mutate(fid: str, name: str) -> tuple[int, list[str]]:
    """壊した図でテストが落ちるか。戻り値：(壊し方の数, 見逃した壊し方)。"""
    muts = getattr(importlib.import_module(name), "MUTATIONS", [])
    survived = []
    if muts:  # 壊していない写しでは通ること（別の理由で落ちているのを「検出した」と数えないため）
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copy(DATA / "html" / f"{fid}.html", tmp)
            r = subprocess.run([sys.executable, "-m", "unittest", name], cwd=HERE, capture_output=True, text=True,
                               env={**os.environ, "AUXFIG_HTML_DIR": tmp})
            if r.returncode != 0:
                return len(muts), ["壊していない写しでテストが落ちた：" + r.stderr[-300:]]
    def one(mut) -> tuple[str | None, str]:
        """1 つの壊し方。戻り値：(見逃したときの説明, 画面に出す行)。"""
        desc, old, new = mut
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copy(DATA / "html" / f"{fid}.html", tmp)
            p = Path(tmp) / f"{fid}.html"
            src = p.read_text(encoding="utf-8")
            if src.count(old) != 1:
                return f"{desc}（図の中に元の文字列がちょうど 1 つ無い：{src.count(old)} 個）", ""
            p.write_text(src.replace(old, new), encoding="utf-8")
            r = subprocess.run([sys.executable, "-m", "unittest", name], cwd=HERE, capture_output=True, text=True,
                               env={**os.environ, "AUXFIG_HTML_DIR": tmp})
            if r.returncode == 0:
                return desc, ""
            hit = sorted(set(re.findall(r"^(?:FAIL|ERROR): (\w+)", r.stderr, re.M)))
            return None, f"   壊し方「{desc}」→ 落ちたテスト {len(hit)}: {', '.join(hit)[:160]}"

    # 壊し方ごとに別のプロセス（別のブラウザ）なので、並べて走らせてよい
    with ThreadPoolExecutor(max_workers=JOBS) as pool:
        for miss, line in pool.map(one, muts):
            if miss:
                survived.append(miss)
            else:
                print(line, flush=True)
    return len(muts), survived


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    do_mut = "--mutate" in sys.argv
    mods = modules(args)
    all_figs = sorted(p.stem for p in (DATA / "html").glob("S*.html"))
    manifest_path = DATA / "checked.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {"figures": {}}
    failed, weak = [], {}
    for fid, name in mods.items():
        print(f"== {fid}", flush=True)
        ok, n = run_module(name)
        entry = dict(manifest["figures"].get(fid) or {})
        sha = hashlib.sha256((DATA / "html" / f"{fid}.html").read_bytes()).hexdigest()
        if not ok:
            failed.append(fid)
            manifest["figures"].pop(fid, None)
            continue
        entry.update(sha256=sha, tests=n)
        if do_mut:
            total, survived = mutate(fid, name)
            entry.update(mutations=total, mutations_survived=len(survived))
            if survived:
                weak[fid] = survived
        elif entry.get("sha256") != (manifest["figures"].get(fid) or {}).get("sha256"):
            entry.pop("mutations", None)  # 図が変わったら、壊して確かめた記録は取り直す
            entry.pop("mutations_survived", None)
        manifest["figures"][fid] = entry
    manifest["note"] = "数値の検査（tests_auxfigs）に通った図と、その HTML の sha256。チューターは一致する図だけを出す。手で書きかえない。"
    if "--dry" in sys.argv:  # 記録を書かない（テストを書いている途中の確認用。複数人が同時に走らせても記録が壊れない）
        print("（--dry：checked.json は書きかえていません）")
    else:
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    no_test = [f for f in all_figs if f not in modules([])]
    print("\n通った図", len(mods) - len(failed), "/", len(mods), "　落ちた図", failed or "なし")
    if do_mut:
        print("壊しても落ちなかったテスト", json.dumps(weak, ensure_ascii=False, indent=1) if weak else "なし")
    if no_test and not args:
        print("テストの無い図（チューターは出さない）", len(no_test), no_test)
    return 1 if failed or weak else 0


if __name__ == "__main__":
    sys.exit(main())
