# calc：計算エンジン（tutor_v2 M5）

数値と手順はすべてここで sympy が作る（LLM は数を作らない）。契約は `schema.py`。

## API

```python
from calc.engine import compute, compute_direct, normalize_value, warm_up, shutdown_workers
from calc.extract_check import validate_extraction, vote

check = validate_extraction(problem, input_text)        # input_text=None（入力欄）なら数字の照合を省く
best, vote_check = vote([p1, p2, p3])                  # 正規化して多数決
res = compute(problem, timeout_s=3.0, max_size=6)      # 別プロセス・時間の上限あり（本番）
res = compute_direct(problem)                          # 今のプロセス（テスト・子プロセスの中）
```

### 入力の形（抽出側と合わせた約束）
- 連立方程式：`matrices["A"]` + `vectors["b"]`、または拡大係数行列 `matrices["Ab"]`
- 1次独立：`matrices["vectors"] = [v1, v2, …]`（各要素が1本のベクトル。列に並べて調べる）
- 内積・外積・大きさ：`vectors["a"]`（と `vectors["b"]`）
- 累乗：`params["n"]`（"3"、負の整数、または文字 "n"＝対角化で一般形）
- 積：`matrices["A"]`・`matrices["B"]`
- LU 分解（`lu`）・ケーリー・ハミルトン（`cayley_hamilton`）・ジョルダン標準形（`jordan`）：`matrices["A"]`（正方）
- シュミットの直交化（`gram_schmidt`）：`matrices["vectors"] = [v1, v2, …]`（independence と同じ。2〜3本、4次元まで）。
  `params["normalize"] = "1"` のときだけ正規化（e1, e2, …）の段を足す
- `method_hint`：`sarrus` / `cofactor` / `row_reduction` / `triangular`（「三角行列にして」）/ `formula` / None
- 成分："-2"、"3/4"、"0.5"（→ 1/2）、"−1"・"ー1"・全角数字、"sqrt(2)"・"√2"、1文字の文字（a, x…）。
  文字は det・rank・solve だけ（それ以外は `unsupported`）。rank・solve は『ピボット ≠ 0』と仮定した一般の答え＋
  仮定が崩れる値（文字が1種類のとき）ごとの結果を `structured["cases"]` に入れる。

### 出力（CalcResult）
- `steps`：教科書の順。`label` は目的（「1列目の (2,1)・(3,1) 成分を0にする（Ⅰ）」）、`ops` は基本変形
  （「2行 − 2×1行」「1行 ↔ 2行」「2行 × (−1/2)」）。末尾の記号は Ⅰ：i行 + k×j行、Ⅱ：i行 × k、Ⅲ：i行 ↔ j行。
  `before`/`after` は sympy の str の成分（"-1"、"3/4"、"1 - λ"）。
- 行列式：2次 ad−bc。3・4次は既定で**教科書の計算法**（「行列式の計算法」例題3.2 の解き方、`method = "textbook"`）：
  (1) 行の共通因子をくくり出す「2 ↶ 1行」（定理3.6 (2)）→ (2) (1,1) 成分を1にする：先頭が1の行と入れかえ「1行 ↔ 4行」
  （符号が変わる、定理3.6 (3)）、「1行 + 2行 × (−1)」で1にする、a₁₁ が1列目を割り切ればそのまま、互除法のような
  「i行 + j行 × k」で1をつくる、最後の手段だけ a₁₁ をくくり出す（分数）→ (3)「1列目の (1,1) 以外を0にする（Ⅰ）」
  「2行 + 1行 × (−1)」→ (4)「a₁₁ã₁₁ で次数を下げる（定理3.4）」（after は1つ小さい行列、value は前に出た数の積）。
  2次になったら ad − bc、最後に「前に出した数を掛ける」。0の行・等しい2行があればそこで 0。整数の行列なら分数は出ない。
  `structured["lowered"] = [{"factor", "size", "det"}]`（下げた後の行列式と、それまでに前に出た数）。
  `method_hint` が `triangular` / `row_reduction`、または5次以上 → 従来の上三角（Ⅰ・Ⅲ のみ）→ 対角成分の積（`method = "row_reduction"`）。
  `sarrus`（3次）・`cofactor`（1行目で展開）も可。文字を含むと余因子展開。
  検算は余因子展開と `Matrix.det()`、教科書の計算法では次数を下げるたびに「前に出た数 × 下げた行列式 = もとの行列式」（`running_factor`）。
- 逆行列：(A | E) の掃き出し（2×2 は公式の段も）。det=0 → `no_inverse`。検算 A·A⁻¹=E。
- 連立方程式：一意／`no_solution`（0 = c の行を記録）／`infinite_solutions`（自由な未知数を t, s … とおく：`x = 1 − t, y = t`）。検算は代入。
- 固有値：|A − λE|（展開と因数分解）→ 各 λ で (A − λE)x = 0 を掃き出し、固有ベクトルは最も簡単な整数ベクトル（最初の0でない成分が正）。
  複素数 → `complex_eigen`、有理数で因数分解できない → `not_factorable`（2次は √ の厳密値＋4桁の近似、3次以上は近似のみ）。
- 対角化：P（固有値の小さい順に固有ベクトルを並べる）・D、検算 P⁻¹AP=D。足りない → `not_diagonalizable`（重複度と固有空間の次元）。
- LU 分解（4次まで）：行の入れかえなし。列ごとに「1列目の (2,1)・(3,1) 成分を0にする（Ⅰ）」（ops「2行 − 2×1行」、
  value に L へ入る倍率）→「掃き出した後の上三角行列が U」→「倍率を並べて L をつくる」。`structured = {"L", "U"}`。
  ピボットが0で下に0でない成分がある → `needs_pivoting`（PA = LU なら可能と説明）。下も全部0の列は倍率0で先へ進む（正則でなくてよい）。
  検算 LU = A と、LU 分解が一つに決まるとき（1〜n−1 列目のピボット ≠ 0）は `Matrix.LUdecomposition()` と一致。
- シュミットの直交化：u1 = v1、k ≥ 2 は「使う内積を計算する」段（value に (vk, uj)・(uj, uj)）と「射影を引いて uk をつくる」段
  （ops に係数 (vk, uj)/(uj, uj)、after・value に uk）。正規化しない（uk のまま）。`structured = {"u", "e"?, "norms"?, "normalized"}`。
  途中で uk = 0 → `not_independent`（vk が前のベクトルの1次結合）。検算：互いの内積が0、rank[v] = rank[u] = rank[v; u]、正規化なら |e| = 1。
- ケーリー・ハミルトン（3次まで）：p(λ) = |A − λE|（3次は −λ³ から。sympy の charpoly は |λE − A| なので (−1)ⁿ 倍して比べる）
  → p(A) の形 → A²（・A³）→ 各項の行列 → 足して O。`structured = {"char_poly", "coefficients"（高い次数から）, "powers", "p_of_A", "is_zero"}`。
- ジョルダン標準形（3次まで）：固有値・固有ベクトルの段（固有値と同じ）→ 重複度と固有空間の次元を比べる
  （等しければ「対角化でき、J は対角行列になる」）→ (A − λE)x = v を解いて一般化固有ベクトル（自由な成分は0）。
  重複度3・次元2 は (A − λE)² = O を使い、A − λE の列から鎖の始まりの v を選ぶ。P は固有値の小さい順・鎖の順、J の細胞は大きい順。
  検算：det P ≠ 0、P⁻¹AP = J、`Matrix.jordan_form()` と細胞（固有値・大きさ）が一致。複素数 → `complex_eigen`、
  有理数で因数分解できない3次以上 → `not_factorable`（2次の √ は厳密に求め、対角化と同じく `not_factorable` のまま P・J を返す）。
- 各操作の上限（LU 4次、ケーリー・ハミルトンとジョルダン 3次、直交化 3本・4次元）を超える → `too_large`。
- `max_size` を超える → `too_large`（手順なし。det・rank は厳密値、固有値は数値近似を『参考』として付ける）。
- 積の大きさが合わない・必要なものが無い → `unsupported`（`structured["error"]` が `size_mismatch` / `missing_object` / `schema` / `symbolic`）。
- `allowed_values`：手順の行列の全成分、各段の値、ops の数、答え・structured の値（重複なし、正規化済み）。
  M7 では説明文の数を `normalize_value()` で同じ形にしてから比べる（"0.50" → "1/2"、"−３" → "-3"）。
  数値近似はそのままの形（"5.3723"）も入っている。

## 時間の上限（`compute`）

- 子プロセスを `python -m calc._worker` で起動し、1行の JSON で問題を渡す（multiprocessing を使わないので親の `__main__` を読み直さない）。
  `select` で待ち、時間を超えたらそのプロセスだけ kill して次の呼び出しで新しく起動する。signal は使わない（FastAPI のスレッドから呼べる）。
- 子プロセスは使い回す（既定 2 本、環境変数 `TUTOR_CALC_WORKERS`）。全部ふさがっていれば最大 timeout+5 秒待つ。
- 計測（macOS, Python 3.12, 3×3 の det、50 回の中央値）：
  - 温まった状態の上乗せ **約 0.4 ms**（compute_direct 1.8 ms → compute 2.2 ms）
  - 最初の1問（起動と sympy の読み込み）**約 430 ms**、打ち切った後の起動 **約 300 ms**
  - 0.5 秒で打ち切る設定の遅い計算は 506 ms で `timeout` が返る
  - 起動時に `warm_up()` を呼ぶと最初の待ちを前倒しできる。POSIX（Linux・macOS）前提（Windows の pipe は select 不可）。

## 抽出の検証（`extract_check`）

- 形（行の長さ・成分が読める）、必要なもの、正方（`not_square` は ok=False だが確認不要：答えとして説明）、
  大きさの整合（積・連立方程式・内積・外積）、上限（`too_large`、文字が3種類以上も）。
- 数字の照合：入力文の数の多重集合 ＝ 成分の多重集合。全角・マイナスの異体字・分数・小数・LaTeX（\frac、pmatrix）を扱い、
  「2×3」「3次」「1行目」「2列目」「例題3.2」「A^5」、添字（x1、a_{12}）は成分に数えない。
  連立方程式の文（x+3y+5z=6、…）は式ごとに係数を読み、1 や 0 が書かれていなくても比べられる。
  行ごとに書かれていれば最初に違う行を指す：「3行目は (2, 1, 4) で合っていますか？」
- `vote`：成分を正規化（"0.5" = "1/2"）して過半数。割れたら最多の候補（同数なら先）を返し、`votes_disagree`・
  `needs_confirmation=True`、次の候補と最初に違う所を確認の文にする（「3行目は (2, −1, 4) で合っていますか？」）。
