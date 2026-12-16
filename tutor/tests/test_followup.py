"""会話の途中の発言を、続きにあたる前の学生の発言（そのまま）につないだ質問にする（core/v2/followup.py）。
LMS の画面の確認：「固有値ってなに？」→「もっと簡単に言って」で、話題が引き継がれず「教科書に無い」と答えた。"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from v2 import followup as FU  # noqa: E402
from v2 import turn as TT  # noqa: E402
from test_v2_turn import FakeLLM, deps  # noqa: E402

HIST = [{"role": "user", "text": "固有値ってなに？"}, {"role": "assistant", "kind": "answer", "text": "固有値とは…"}]


class NeedsShortOnlyTests(unittest.TestCase):
    """TUTOR_FOLLOWUP=short：前の決め方（短く、前を指す言葉がある発言だけ）。"""

    def setUp(self):
        p = mock.patch.dict(os.environ, {"TUTOR_FOLLOWUP": "short"})
        p.start()
        self.addCleanup(p.stop)

    def test_followups(self):
        for t in ["もっと簡単に言って", "じゃあ固有ベクトルは？", "なんで？具体例で見せて", "例を1つ出して", "その行列の行列式は？"]:
            self.assertTrue(FU.needs(t, HIST), t)

    def test_not_followups(self):
        self.assertFalse(FU.needs("もっと簡単に言って", []))  # 会話の最初
        self.assertFalse(FU.needs("行列式ってそもそも何？", HIST))  # 前を指す言葉が無い
        self.assertFalse(FU.needs("A=[[1,2],[3,4]] の逆行列を余因子を使って出して、そのあと検算のやり方も教えてほしい。", HIST))  # 長い


class NeedsTests(unittest.TestCase):
    """既定：会話の途中の発言はすべて書き直しにかける（前を指す言葉が無い「(2,2)だけもう一回」も）。"""

    def setUp(self):
        p = mock.patch.dict(os.environ, {"TUTOR_FOLLOWUP": "1"})
        p.start()
        self.addCleanup(p.stop)

    def test_every_message_in_a_conversation(self):
        for t in ["もっと簡単に言って", "(1,2)だけもう一回", "行列式ってそもそも何？",
                  "A=[[1,2],[3,4]] の逆行列を余因子を使って出して、そのあと検算のやり方も教えてほしい。"]:
            self.assertTrue(FU.needs(t, HIST), t)

    def test_not_at_the_start_or_empty(self):
        self.assertFalse(FU.needs("もっと簡単に言って", []))
        self.assertFalse(FU.needs("もっと簡単に言って", None))
        self.assertFalse(FU.needs("  ", HIST))
        self.assertFalse(FU.needs("もっと簡単に言って", [{"role": "assistant", "text": "こんにちは"}]))

    def test_off(self):
        with mock.patch.dict(os.environ, {"TUTOR_FOLLOWUP": "0"}):
            self.assertFalse(FU.enabled())


def _h(*pairs):
    """(学生の発言, チューターの答え) の組から会話の記録を作る。"""
    out = []
    for u, a in pairs:
        out += [{"role": "user", "text": u}, {"role": "assistant", "kind": "answer", "text": a}]
    return out


def _j(text, *parts):
    """つないだ質問（今の発言が先、そのあと前の発言）。"""
    return text + FU.SEP + "\n".join(parts)


def _use(*nums):
    return json.dumps({"use": list(nums)})


class RewriteTests(unittest.TestCase):
    """モデルは前の学生の発言を番号で選ぶだけ。質問はコードが、選んだ発言そのまま＋今の発言そのままでつなぐ。"""
    H = _h(("A = [[4,7],[2,9]], B = [[1,-5],[3,6]] のとき AB は？", "AB = [[-17,22],[-25,44]]"),
           ("そもそも行列式って何？", "行列式は…"))

    def _rw(self, out, text="(1,2)だけもう一回", hist=None, check_q=""):
        info = {}
        llm = mock.Mock()
        llm.json.return_value = out
        q = FU.rewrite(llm, text, self.H if hist is None else hist, info, check_q=check_q)
        return q, info, llm

    def test_joins_the_chosen_message_verbatim(self):
        q, info, _ = self._rw({"use": [1]})
        self.assertEqual(q, _j("(1,2)だけもう一回", "A = [[4,7],[2,9]], B = [[1,-5],[3,6]] のとき AB は？"))
        self.assertEqual(info["use"], [1])

    def test_nothing_chosen(self):
        q, info, _ = self._rw({"use": []}, text="固有値ってなに？")
        self.assertIsNone(q)
        self.assertEqual(info["use"], [])

    def test_bad_numbers_are_dropped(self):
        q, info, _ = self._rw({"use": [7, "1", True, 0, -1]})
        self.assertIsNone(q)  # 確かめの問題が無いので 0 も使えない
        self.assertEqual(info["dropped"], [7, "1", True, 0, -1])
        q, _, _ = self._rw({"use": [2, 1, 1]})
        self.assertEqual(q, _j("(1,2)だけもう一回", "A = [[4,7],[2,9]], B = [[1,-5],[3,6]] のとき AB は？",
                               "そもそも行列式って何？"))  # 古い順、重ねない

    def test_not_a_dict(self):
        self.assertIsNone(self._rw(["1"])[0])
        self.assertIsNone(self._rw(None)[0])

    def test_tutor_text_is_never_joined(self):
        # チューターの答えの文（確かめていない値）は番号が付かず、つなげない
        listing, items = FU._listing(self.H)
        self.assertEqual(len(items), 2)
        self.assertNotIn("[[-17,22],[-25,44]]", "\n".join(items))
        self.assertIn("チューター: AB = [[-17,22],[-25,44]]", listing)  # 読むためには見せる
        self.assertIn("[1] 学生: A = [[4,7],[2,9]]", listing)

    def test_earlier_joined_question_is_not_nested(self):
        # 前につないだ質問（"asked"）はつながない。学生が打った文だけ（入れ子にすると、決め直す前の古い行列も入る：r21）
        hist = _h(("A = [[1,2],[3,4]] の行列式は？", "-2"))
        hist += [{"role": "user", "text": "じゃあ A = [[2,1],[1,1]] だったら？",
                  "asked": _j("じゃあ A = [[2,1],[1,1]] だったら？", "A = [[1,2],[3,4]] の行列式は？")},
                 {"role": "assistant", "text": "1 です。"}]
        q, info, _ = self._rw({"use": [2]}, text="その逆行列は？", hist=hist)
        # 選んだ発言に行列があれば、たどらない（r35）
        self.assertEqual(q, _j("その逆行列は？", "じゃあ A = [[2,1],[1,1]] だったら？"))
        self.assertNotIn("[[1,2],[3,4]]", q)
        self.assertNotIn("chain", info)

    def test_chain_of_follow_ups_carries_the_original_problem(self):
        # 「じゃあ右辺を 9 にしたら？」→「そのとき z は？」：選んだ発言がつないでいた元の問題もつなぐ（sel12 の m002・m017）
        orig = "x + y + z = 6, x - y = 4, y + z = 5 を解いて"
        hist = _h((orig, "…"))
        hist += [{"role": "user", "text": "じゃあ右辺の 6 を 9 にしたら？", "asked": _j("じゃあ右辺の 6 を 9 にしたら？", orig)},
                 {"role": "assistant", "text": "…"}]
        q, info, _ = self._rw({"use": [2]}, text="そのとき z は？", hist=hist)
        self.assertEqual(q, _j("そのとき z は？", orig, "じゃあ右辺の 6 を 9 にしたら？"))
        self.assertEqual(info["chain"], [1])
        # 多ければ、いちばん古いもの（元の問題）と新しい順に MAX_CHAIN まで
        hist = _h((orig, "…"))
        prev = [orig]
        for n in range(2, 7):
            said = f"続き{n}"
            hist += [{"role": "user", "text": said, "asked": _j(said, *prev)}, {"role": "assistant", "text": "…"}]
            prev = [*prev, said]
        q, info, _ = self._rw({"use": [4]}, text="で？", hist=hist)  # 収まれば、元の問題から順にすべて
        self.assertEqual(q.split(FU.SEP, 1)[1].split("\n"), [orig, "続き2", "続き3", "続き4"])
        q, info, _ = self._rw({"use": [6]}, text="で？", hist=hist)  # 長すぎれば、たどらない（間を切らない：r35）
        self.assertEqual(q, _j("で？", "続き6"))
        q, info, _ = self._rw({"use": [5, 6]}, text="で？", hist=hist)  # 複数を選んだら、たどらない（r35）
        self.assertEqual(q, _j("で？", "続き5", "続き6"))
        q, info, _ = self._rw({"use": [2, 3]}, text="で？", hist=hist)
        self.assertEqual(q, _j("で？", "続き2", "続き3"))
        self.assertNotIn("chain", info)

    def test_traced_messages_replaced_by_other_data_are_not_joined(self):
        # たどった発言の行列が、あとで名前なし・別の名前の行列に変わっていたら、たどった発言はつながない（r34）
        for old, new in (("[[2,7],[1,8]] の行列式は？", "じゃあ [[6,1],[5,3]] だったら？"),
                         ("A=[[2,7],[1,8]] の行列式は？", "じゃあ [[6,1],[5,3]] だったら？"),
                         ("A=[[2,7],[1,8]] の行列式は？", "じゃあ B=[[6,1],[5,3]] だったら？")):
            hist = _h((old, "…")) + [{"role": "user", "text": new, "asked": _j(new, old)}, {"role": "assistant", "text": "…"}]
            q, info, _ = self._rw({"use": [2]}, text="その逆行列は？", hist=hist)
            self.assertEqual(q, _j("その逆行列は？", new), old)
            self.assertNotIn("chain", info)
        # データの無い続きの先で、別の名前の行列に変わっていたら、たどらない
        old, mid = "A=[[2,7],[1,8]] の行列式は？", "じゃあトレースは？"
        hist = _h((old, "…")) + [{"role": "user", "text": mid, "asked": _j(mid, old)}, {"role": "assistant", "text": "…"}]
        hist += _h(("B=[[6,1],[5,3]] は？", "…"))
        q, info, _ = self._rw({"use": [2]}, text="なんで？", hist=hist)
        self.assertEqual(q, _j("なんで？", mid))
        self.assertNotIn("chain", info)

    def test_chain_needs_a_single_choice_without_data(self):
        # 複数を選んだとき、選んだ発言・今の発言に行列があるときは、たどらない（r35）
        p1, p2, p3 = "A=[[2,7],[1,8]] の行列式は？", "A=[[6,1],[5,3]] の行列式は？", "じゃあ逆行列は？"
        hist = _h((p1, "…"), (p2, "…")) + [{"role": "user", "text": p3, "asked": _j(p3, p2)}, {"role": "assistant", "text": "…"}]
        q, info, _ = self._rw({"use": [1, 3]}, text="最初の A でも逆行列を求めて", hist=hist)
        self.assertNotIn("[[6,1],[5,3]]", q)
        self.assertNotIn("chain", info)
        q, info, _ = self._rw({"use": [3]}, text="じゃあ A=[[4,9],[1,3]] だったら？", hist=hist)
        self.assertNotIn("chain", info)
        q, info, _ = self._rw({"use": [3]}, text="なんで？", hist=hist)  # 1 つでデータが無ければたどる
        self.assertEqual(info["chain"], [2])

    def test_chain_matches_whole_lines_only(self):
        # 短い発言（「2」）が、つないだ文の行列の中に当たってたどられない（r35）
        p1 = "A=[[2,7],[1,8]] の行列式は？"
        hist = _h(("2", "…"), (p1, "…")) + [{"role": "user", "text": "じゃあトレースは？", "asked": _j("じゃあトレースは？", p1)},
                                           {"role": "assistant", "text": "…"}]
        q, info, _ = self._rw({"use": [3]}, text="なんで？", hist=hist)
        self.assertEqual(info["chain"], [2])

    def test_redefinition_in_unselected_later_message_masks(self):
        # 選ばなかったあとの発言で A が決め直されていたら、選んだ発言の古い A は伏せる（sel12 の m021）
        hist = _h(("A = [[2,7],[1,8]] の逆行列は？", "…"), ("A = [[6,1],[5,3]] にしたら行列式は？", "…"))
        q, _, _ = self._rw({"use": [1]}, text="このAの逆行列は？", hist=hist)
        self.assertNotIn("[[2,7],[1,8]]", q)

    def test_check_question(self):
        cq = "B = [[3,1],[2,5]] の逆行列を求めてください（行列で答えてください。例: 1 2 / 3 4）。"
        q, info, llm = self._rw({"use": [0]}, text="[[5,-1],[-2,3]]/13 で合ってる？", check_q=cq)
        self.assertEqual(q, "[[5,-1],[-2,3]]/13 で合ってる？" + FU.SEP_CQ + "B = [[3,1],[2,5]] の逆行列を求めてください。")  # 例は外す
        self.assertIn("[0] チューター（確かめの問題", llm.json.call_args[0][2])
        # 学生の発言と一緒に選んだら、学生の発言だけ（確かめの問題は同じ名前で値を変えた行列を使う）
        q, info, _ = self._rw({"use": [0, 1]}, text="BAのほうは？", check_q=cq)
        self.assertEqual(q, _j("BAのほうは？", "A = [[4,7],[2,9]], B = [[1,-5],[3,6]] のとき AB は？"))
        self.assertEqual(info["use"], [1])

    def test_check_question_answer_with_a_miscopied_matrix_is_not_joined(self):
        # 確かめの問題の B を写し間違えた答えは、同じ名前で値の違う B が並ぶので、確かめの問題につながない（r32）
        cq = "B = [[2,7],[1,8]] の行列式を求めてください。"
        q, info, _ = self._rw({"use": [0]}, text="B=[[2,7],[1,9]] で計算したら 11 になったけど合ってる？", check_q=cq)
        self.assertIsNone(q)
        self.assertEqual(info["rejected"], "check_question_with_data")
        q, _, _ = self._rw({"use": [0]}, text="B=[[2,7],[1,8]] で 9 になったけど合ってる？", check_q=cq)  # 同じ値ならつなぐ
        self.assertIn(FU.SEP_CQ, q)

    def test_check_question_needs_an_answer_like_message(self):
        # 確かめの問題の答えに見えない発言（「じゃあ固有値は？」）に 0 が返っても、確かめの問題にはつながない（r22）
        cq = "B = [[3,1],[2,5]] の行列式を求めてください。"
        q, info, _ = self._rw({"use": [0]}, text="じゃあ固有値は？", check_q=cq)
        self.assertIsNone(q)
        self.assertEqual(info["use"], [])

    def test_check_question_body(self):
        self.assertEqual(FU._cq_body("同じ手順で解いてみましょう。\n\nB = [[1,2],[0,1]] の外積を求めてください（例: (1, 2, 3)）。"),
                         "B = [[1,2],[0,1]] の外積を求めてください。")

    def test_redefined_names_are_masked(self):
        # 選んだ発言の A が、あとの発言・今の発言で別の行列に決め直されていたら、その A の中身を伏せる（r22）
        hist = _h(("A = [[1,2],[3,4]] の行列式は？", "-2"), ("じゃあ A = [[2,1],[1,1]] だったら？", "1"))
        q, info, _ = self._rw({"use": [1, 2]}, text="その逆行列は？", hist=hist)
        self.assertEqual(q, _j("その逆行列は？", "A = （決め直す前の行列） の行列式は？", "じゃあ A = [[2,1],[1,1]] だったら？"))
        self.assertEqual(info["redefined"], 1)
        q, _, _ = self._rw({"use": [1]}, text="じゃあ A = [[5,1],[1,1]] のときは？", hist=hist)
        self.assertEqual(q, _j("じゃあ A = [[5,1],[1,1]] のときは？", "A = （決め直す前の行列） の行列式は？"))
        hist2 = _h((r"$A=\begin{pmatrix}1&2\\3&4\end{pmatrix}$ の逆行列", "…"))
        q, _, _ = self._rw({"use": [1]}, text="A = [[5,1],[1,1]] なら？", hist=hist2)
        self.assertNotIn("pmatrix", q)
        q, _, _ = self._rw({"use": [1]}, text="A = [[1, 2], [3, 4]] の逆行列は？", hist=hist)  # 同じ行列ならそのまま
        self.assertIn("[[1,2],[3,4]]", q)

    def test_mask_positions_follow_normalized_text(self):
        # scan の位置は正規化した文の上のもの。「…」「⁻¹」で長さが変わっても、伏せる範囲がずれない（r24）
        hist = _h(("えっと…A⁻¹ を求めたい。A = [[2,7],[1,8]] の逆行列は？", "…"),
                  ("…A=[[2,7],[1,8]],B=[[0,2],[3,0]] のとき AB は？", "…"))
        q, _, _ = self._rw({"use": [1]}, text="A=[[6,1],[5,3]] だったら？", hist=hist)
        self.assertNotIn("[[2,7]", q)
        self.assertIn("A = （決め直す前の行列） の逆行列は?", q)  # 長さが変わる発言は正規化した文で
        q, _, _ = self._rw({"use": [2]}, text="A=[[6,1],[5,3]] だったら？", hist=hist)
        self.assertNotIn("[[2,7]", q)
        self.assertIn("A=（決め直す前の行列）,B=[[0,2],[3,0]] のとき AB は?", q)

    def test_named_vectors_are_masked(self):
        # 名前つきのベクトルも、決め直されたら伏せる（同じ名前の b が 2 つ入らないように：r24）
        for old in ("b=(4,9)", "b=[4,9]"):
            hist = _h((f"A=[[2,7],[1,8]], {old} のとき Ax=b を解いて", "…"))
            q, info, _ = self._rw({"use": [1]}, text="b=(7,6) だったら？", hist=hist)
            self.assertNotIn("4,9", q, old)
            self.assertIn("A=[[2,7],[1,8]]", q)
            self.assertEqual(info["redefined"], 1)

    def test_masked_parts_with_claims_are_dropped(self):
        # 伏せた発言に学生の答え（「9 ですか」「-2 で合ってる？」「9 だと思う」）があれば、つながない（r24）
        for said in ("A=[[2,7],[1,8]] の行列式は 9 ですか？", "A=[[2,7],[1,8]] の行列式、-2 で合ってる？",
                     "A=[[2,7],[1,8]] の行列式は 9 だと思う"):
            q, _, _ = self._rw({"use": [1]}, text="A=[[6,1],[5,3]] だったら？", hist=_h((said, "…")))
            self.assertIsNone(q, said)
        # 数の無い問いは、伏せて残す
        q, _, _ = self._rw({"use": [1]}, text="A=[[6,1],[5,3]] だったら？", hist=_h(("A=[[2,7],[1,8]] の行列式は何ですか？", "…")))
        self.assertEqual(q, _j("A=[[6,1],[5,3]] だったら？", "A=（決め直す前の行列） の行列式は何ですか？"))
        # 言い回しに関係なく、伏せた所の外に数・名前の無い行列・ベクトルが残れば外す。主張の言い回しも外す（r25）
        for said in ("A=[[2,7],[1,8]] の逆行列は [[8,-7],[-1,2]]/9 かな？", "A=[[2,7],[1,8]] の固有ベクトルは (7,-1)？",
                     "A=[[2,7],[1,8]] の行列式、9 だよね？", "A=[[2,7],[1,8]] の det、9 だった", "A=[[2,7],[1,8]] の固有値は 1 と 9？",
                     "A=[[2,7],[1,8]] は正則じゃないと思うけど合ってる？", "A=[[2,7],[1,8]] に掛けてみたら単位行列"):
            q, _, _ = self._rw({"use": [1]}, text="A=[[6,1],[5,3]] だったら？", hist=_h((said, "…")))
            self.assertIsNone(q, said)
        # 確かめの問題への答えにつないだ発言は、新しい行列と一緒にはつながない（r30）
        joined = "9 で合ってる？" + FU.SEP_CQ + "A = [[2,7],[1,8]] の行列式を求めてください。"
        hist = [{"role": "user", "text": "9 で合ってる？", "asked": joined}, {"role": "assistant", "text": "…"}]
        q, _, _ = self._rw({"use": [1]}, text="A=[[6,1],[5,3]] だったら？", hist=hist)
        self.assertIsNone(q)

    def test_masked_parts_with_named_answers_are_dropped(self):
        # 名前を付けた答え（「は v=(…)？」「は B=[[…]] かな」）も、伏せた発言に残れば外す。条件として並べた行列は残す（r26）
        new = "A=[[6,1],[5,3]] だったら？"
        for said in ("A=[[2,7],[1,8]] の固有ベクトルは v=(7,-1)？", "A=[[2,7],[1,8]] の逆行列は B=[[8,-7],[-1,2]] かな",
                     "A=[[2,7],[1,8]], b=(4,9) の解は x=(8,6)？"):
            q, _, _ = self._rw({"use": [1]}, text=new, hist=_h((said, "…")))
            self.assertIsNone(q, said)
        for said in ("A=[[2,7],[1,8]], b=(4,9) のとき Ax=b を解いて", "A=[[2,7],[1,8]], B=[[0,2],[3,0]] のとき AB は？"):
            q, _, _ = self._rw({"use": [1]}, text=new, hist=_h((said, "…")))
            self.assertIsNotNone(q, said)

    def test_check_question_part_is_joined_only_without_other_data(self):
        # 確かめの問題の行は、ほかに選んだ発言にも今の発言にも行列・ベクトル・連立方程式が無いときだけつなぐ（r30）
        def cq(body, said="合ってる？"):
            j = said + FU.SEP_CQ + body
            return [{"role": "user", "text": said, "asked": j}, {"role": "assistant", "text": "…"}]
        det = cq("$$B = \\begin{pmatrix}2 & 7\\\\ 1 & 8\\end{pmatrix}$$ $|B|$ を求めてください。")
        for text in ("これの逆行列は？", "(2,2)成分だけもう一回", "(1,1)成分と(2,2)成分の出し方をもう一回"):
            q, _, _ = self._rw({"use": [1]}, text=text, hist=det)
            self.assertIn("pmatrix", q, text)
        ab = cq("$$(A\\,|\\,\\boldsymbol{b}) = \\begin{pmatrix}2 & 7 & 4\\\\ 1 & 8 & 9\\end{pmatrix}$$ を解いてください。")
        for hist, text in ((det, "A=[[6,1],[5,3]] だったら？"), (det, "今度は A=[[6,1],[5,3]] で同じのをやって"),
                           (det, "[[6,1],[5,3]] ならどう？"), (det, "じゃあ固有ベクトルは (7,-1) であってる？"),
                           (det, "じゃあ [[6,1],[5,3]] の行列式は何ですか"), (ab, "右辺のベクトルが b=(8,6) のとき解は？"),
                           (ab, "じゃあ 2x+y=5, x-y=3 だったらどう解く？")):
            q, info, _ = self._rw({"use": [1]}, text=text, hist=hist)
            self.assertIsNone(q, text)
            self.assertEqual(info["rejected"], "check_question_with_data")
        # ほかに選んだ発言に行列があっても（前の問題・あとで出した新しい行列）、つながない
        prob = _h(("A=[[2,7],[1,8]] の固有値は？", "…")) + det
        q, _, _ = self._rw({"use": [1, 2]}, text="じゃあ固有ベクトルは？", hist=prob)
        self.assertIsNone(q)
        later = det + _h(("A=[[6,1],[5,3]] だったら？", "…"))
        q, _, _ = self._rw({"use": [1, 2]}, text="じゃあその行列式は？", hist=later)
        self.assertIsNone(q)
        # 確かめの問題の行が 2 つなら、つながない（r31）
        ab2 = cq("$$(A\\,|\\,\\boldsymbol{b}) = \\begin{pmatrix}6 & 1 & 2\\\\ 5 & 3 & 4\\end{pmatrix}$$ を解いてください。", "-2 ですか？")
        q, info, _ = self._rw({"use": [1, 2]}, text="なんでそうなるの？", hist=ab + ab2)
        self.assertIsNone(q)
        self.assertEqual(info["rejected"], "check_question_with_data")
        # 添字つきの連立方程式も新しいデータ（r31）
        for text in ("じゃあ x_1+x_2=3, x_1-x_2=1 だったら？", "じゃあ x₁+x₂=3, x₁−x₂=1 だったら？",
                     "じゃあ $x_{1}+x_{2}=3,\\ x_{1}-x_{2}=1$ だったら？"):
            q, _, _ = self._rw({"use": [1]}, text=text, hist=ab)
            self.assertIsNone(q, text)
        # 行列の無い発言とは一緒につなぐ
        plain = _h(("そもそも行列式って何？", "…")) + det
        q, _, _ = self._rw({"use": [1, 2]}, text="なんでそうなるの？", hist=plain)
        self.assertIn("そもそも行列式って何？", q)
        self.assertIn("pmatrix", q)

    def test_named_answers_after_separators_are_dropped(self):
        # 「は、v=」「: v=」「→ B=」と、名前つきのものが残る「ですか」「かな」も外す（r27）
        for said in ("A=[[2,7],[1,8]] の固有ベクトルは、v=(7,-1)？", "A=[[2,7],[1,8]] の固有ベクトル: v=(7,-1)?",
                     "A=[[2,7],[1,8]] の逆行列 → B=[[8,-7],[-1,2]] ？", "A=[[2,7],[1,8]] の固有ベクトル v=(7,-1) ですか",
                     "A=[[2,7],[1,8]], b=(4,9) で Ax=b の解、x=(8,6) かな"):
            q, _, _ = self._rw({"use": [1]}, text="A=[[6,1],[5,3]] だったら？", hist=_h((said, "…")))
            self.assertIsNone(q, said)
        q, _, _ = self._rw({"use": [1]}, text="A=[[6,1],[5,3]] だったら？", hist=_h(("A=[[2,7],[1,8]]、b=(4,9) のとき Ax=b を解いて", "…")))
        self.assertIsNotNone(q)

    def test_answer_like_message_with_check_question_and_others_is_not_joined(self):
        # 答えに見える言葉のある発言で [0] とほかの番号が一緒に返ったら、つながない。確かめの問題だけにすると「何ですか」の
        # 問いが確かめの問題の行列で答えられ（r25）、元の問題だけにすると答えが元の問題で判定される（r24）
        cq = "B = [[0,2],[3,0]] は正則か答えてください。"
        for text in ("正則だと思うけど正しい？", "固有ベクトルは何ですか"):
            q, info, _ = self._rw({"use": [0, 1]}, text=text, check_q=cq)
            self.assertIsNone(q, text)
            self.assertEqual(info["rejected"], "check_and_others")

    def test_subscripted_names_are_compared_as_a_whole(self):
        # scan は a_1・a_2 を同じ「a」と読む。同じ名前のものは並びごと比べ、1 つでも違えば伏せる（r25）
        hist = _h(("a_1=(4,9), a_2=(7,6) をグラム・シュミットで直交化して", "…"))
        q, _, _ = self._rw({"use": [1]}, text="じゃあ a_1=(8,6), a_2=(7,6) なら？", hist=hist)
        self.assertNotIn("(4,9)", q)
        q, _, _ = self._rw({"use": [1]}, text="a_1=(4,9), a_2=(7,6) の長さは？", hist=hist)  # 同じなら伏せない
        self.assertIn("(4,9)", q)

    def test_vec1_mask_keeps_the_name(self):
        hist = _h(("A=[[2,7],[1,8]], b=[4,9] のとき Ax=b を解いて", "…"))
        q, _, _ = self._rw({"use": [1]}, text="b=(7,6) だったら？", hist=hist)
        self.assertIn("b=（決め直す前の行列）", q)

    def test_other_notations_are_masked_too(self):
        # 後ろの段が行列として読む書き方（スラッシュ・MATLAB 風）で決め直しても伏せる（r23）
        hist = _h(("A = [[1,2],[3,4]] の行列式は？", "-2"))
        for new in ["じゃあ A = 2 0 / 0 3 だったら？", "じゃあ A=[2 0;0 3] だったら？"]:
            q, _, _ = self._rw({"use": [1]}, text=new, hist=hist)
            self.assertIn("（決め直す前の行列）", q, new)
            self.assertNotIn("[[1,2],[3,4]]", q, new)

    def test_masked_message_with_the_student_result_is_not_joined(self):
        # 伏せた発言の「-2 になった」は、新しい A についての主張に読める（r23）
        hist = _h(("A=[[1,2],[3,4]] の行列式を計算したら -2 になった。合ってる？", "はい"))
        q, info, _ = self._rw({"use": [1]}, text="じゃあ A=[[2,0],[0,3]] だったら？", hist=hist)
        self.assertIsNone(q)
        self.assertEqual(info["redefined"], 1)

    def test_choice_ids_are_not_offered(self):
        hist = _h(("A = [[1,2],[3,4]] の行列式は？", "-2"), ("more_detail", "…"), ("op:det", "…"))
        _, items = FU._listing(hist)
        self.assertEqual(items, ["A = [[1,2],[3,4]] の行列式は？"])

    def test_check_question_join_is_offered_as_the_check_question(self):
        # 確かめの問題への答えにつないだ発言は、続きとしては確かめの問題の文をつなぐ。学生の古い答えはつながない（r23・r25）。
        # モデルにもその問題を見せる
        joined = "5 で合ってる？" + FU.SEP_CQ + "B = [[3,1],[1,2]] の行列式を求めてください。"
        hist = _h(("A = [[1,2],[3,4]] の行列式は？", "-2")) + [{"role": "user", "text": "5 で合ってる？", "asked": joined},
                                                            {"role": "assistant", "text": "はい"}]
        listing, items = FU._listing(hist)
        self.assertEqual(items[1], FU.CQ_PART + "B = [[3,1],[1,2]] の行列式を求めてください。")
        self.assertIn("[2] 学生: 5 で合ってる？（チューターが出した確かめの問題への答え。その問題: B = [[3,1],[1,2]]", listing)

    def test_too_long(self):
        hist = _h(("A = " + "[[1,2],[3,4]] " * 15 + "の逆行列", "…"), ("B = " + "[[5,6],[7,8]] " * 15 + "の逆行列", "…"),
                  ("C = " + "[[1,1],[1,0]] " * 15 + "の逆行列", "…"), ("D = " + "[[2,1],[1,1]] " * 15 + "の逆行列", "…"),
                  ("E = " + "[[3,1],[1,1]] " * 15 + "の逆行列", "…"))
        q, info, _ = self._rw({"use": [1, 2, 3, 4, 5]}, text="全部の積は？", hist=hist)
        self.assertIsNotNone(q)  # 新しいほうの 3 つまで
        self.assertNotIn("A = ", q)
        long_hist = [{"role": "user", "text": "x" * 1190}, {"role": "assistant", "text": "…"}]
        q, info, _ = self._rw({"use": [1]}, text="全部の積は？", hist=long_hist)
        self.assertIsNone(q)
        self.assertEqual(info["rejected"], "too_long")


class ListingTests(unittest.TestCase):
    def test_six_exchanges(self):
        hist = []
        for i in range(7):
            hist += [{"role": "user", "text": f"質問{i}"}, {"role": "assistant", "text": f"答え{i}"}]
        listing, items = FU._listing(hist)
        self.assertNotIn("質問0", listing)
        self.assertEqual(items[0], "質問1")
        self.assertIn("答え6", listing)

    def test_matrix_only_messages_are_skipped(self):
        _, items = FU._listing([{"role": "user", "text": "[matrix]"}, {"role": "assistant", "text": "…"}])
        self.assertEqual(items, [])

    def test_lead_and_strip(self):
        q = _j("その行列式は？", "A = [[4,7],[2,9]] の逆行列は？")
        lead = FU.lead_line(q)
        self.assertEqual(FU.lead_line(q, check=True), "（確かめの問題への答えとして答えます）")
        self.assertEqual(lead, "（前の「A = [[4,7],[2,9]] の逆行列は？」の続きとして答えます）")
        self.assertEqual(FU.strip_lead(lead + "\n\n答えは 22 です。"), "答えは 22 です。")
        self.assertEqual(FU.strip_lead("（「固有値とは？」として答えます）\n\n本文"), "本文")
        self.assertEqual(FU.strip_lead("（確かめの問題への答えとして答えます）\n\n本文"), "本文")
        self.assertEqual(FU.strip_lead("答えは 3 です。"), "答えは 3 です。")
        long = _j("なんで？", "x" * 110 + " $A=[[1,2],[3,4]]$ の行列式")
        self.assertEqual(FU.lead_line(long).count("$") % 2, 0)  # 数式の途中で切らない
        long2 = _j("なんで？", "x" * 100 + " $$A=\\begin{pmatrix}2&1\\\\0&3\\end{pmatrix}$$ の行列式")
        self.assertEqual(FU.lead_line(long2).count("$$") % 2, 0)  # $$…$$ の途中でも切らない
        long3 = _j("なんで？", FU.CQ_PART + "$$B=\\begin{pmatrix}" + "1&0&2\\\\" * 12 + "\\end{pmatrix}$$ の階数を求めてください。")
        self.assertIn("（式） の階数を求めてください", FU.lead_line(long3))  # 長い式で中身が空にならない（r26）
        long4 = _j("なんで？", "$A=" + "\\begin{pmatrix}1&0\\\\0&1\\end{pmatrix}" * 4 + "$ の行列式を求めてください。")
        self.assertIn("（式） の行列式を求めてください", FU.lead_line(long4))  # インラインの長い $…$ も（r27）
        long5 = _j("なんで？", "x" * 60 + " $A$ を使って、" + "あ" * 50 + " $x$ を求める式")
        self.assertIn("$A$ を使って", FU.lead_line(long5))  # 2 つの短い式のあいだの文を式とみなさない（r28）


    def test_only_check_question_only_joins_are_offered_as_joined(self):
        # [0] だけでつないだ形（SEP を含まない）だけを、つないだ形で出す。学生の発言にもつないだ形は、学生の文で出す
        # （次の回に形ごとつながって入れ子が深くなる：r24）
        cq_join = "9 で合ってる？" + FU.SEP_CQ + "A = [[2,7],[1,8]] の行列式を求めてください。"
        nested = _j("逆行列は？", cq_join)
        hist = [{"role": "user", "text": "9 で合ってる？", "asked": cq_join}, {"role": "assistant", "text": "…"},
                {"role": "user", "text": "逆行列は？", "asked": nested}, {"role": "assistant", "text": "…"}]
        _, items = FU._listing(hist)
        self.assertEqual(items, [FU.CQ_PART + "A = [[2,7],[1,8]] の行列式を求めてください。", "逆行列は？"])

    def test_lead_for_follow_up_of_a_check_answer(self):
        # 確かめの問題への答えにつないだ発言の続きは、ふつうの続きの 1 行（r24）
        cq_join = "9 で合ってる？" + FU.SEP_CQ + "A = [[2,7],[1,8]] の行列式を求めてください。"
        lead = FU.lead_line(_j("逆行列は？", cq_join))
        self.assertTrue(lead.startswith("（前の「9 で合ってる？ ／ 確かめの問題: A = [[2,7],[1,8]]"), lead)
        self.assertEqual(FU.lead_line(cq_join), "（確かめの問題への答えとして答えます）")


class RewriteInTurnTests(unittest.TestCase):
    H = _h(("A = [[4,7],[2,9]], B = [[1,-5],[3,6]] のとき AB は？", "AB = …"))

    def _run(self, state, text, llm, looks=None):
        seen = []

        def fake_route(ctx, t):
            seen.append((t, ctx.said))
            return ctx.response("answer", "答えは 22 です。")

        with mock.patch.dict(os.environ, {"TUTOR_FOLLOWUP": "1"}), \
                mock.patch.object(TT, "_route_text", side_effect=fake_route), \
                mock.patch.object(TT.CQ, "looks_like_answer", side_effect=looks or (lambda cq, t: False)):
            resp, st = TT.handle_turn(state, {"text": text}, deps(llm))
        return seen, resp, st

    def test_joined_question_is_answered_and_shown(self):
        llm = FakeLLM(followup=_use(1))
        seen, resp, st = self._run({"history": self.H}, "(1,2)だけもう一回", llm)
        q = _j("(1,2)だけもう一回", "A = [[4,7],[2,9]], B = [[1,-5],[3,6]] のとき AB は？")
        self.assertEqual(seen, [(q, "(1,2)だけもう一回")])  # 学生の答え・途中を読むコードは今の発言だけ
        self.assertTrue(resp["text_md"].startswith("（前の「A = [[4,7],[2,9]], B = [[1,-5],[3,6]] のとき AB は？」の続きとして答えます）"))
        self.assertEqual(resp["debug"]["followup"]["use"], [1])
        self.assertEqual(st["history"][-2], {"role": "user", "text": "(1,2)だけもう一回", "asked": q})
        self.assertEqual(st["history"][-1]["text"], "答えは 22 です。")  # 受け取り方の 1 行は記録に残さない
        user = llm.calls[0]["kwargs"]["messages"][1]["content"]
        self.assertIn("[1] 学生: A = [[4,7],[2,9]]", user)

    def test_nothing_chosen_answers_the_message(self):
        seen, resp, _ = self._run({"history": self.H}, "固有値ってなに？", FakeLLM(followup=_use()))
        self.assertEqual(seen, [("固有値ってなに？", None)])
        self.assertEqual(resp["text_md"], "答えは 22 です。")

    def test_failure_falls_back_to_text(self):
        seen, _, _ = self._run({"history": self.H}, "BAは？", FakeLLM(followup=RuntimeError("bad")))
        self.assertEqual(seen, [("BAは？", None)])

    def test_slow_call_falls_back_to_text(self):
        import httpx
        import openai

        exc = openai.APITimeoutError(request=httpx.Request("POST", "http://x"))
        seen, _, _ = self._run({"history": self.H}, "BAは？", FakeLLM(followup=exc))
        self.assertEqual(seen, [("BAは？", None)])

    def test_question_mark_answer_to_a_check_question_is_not_joined(self):
        # 「？」を外すと確かめの問題の答えに見える発言は、短く前を指す発言でなければこの段にかけない
        llm = FakeLLM(followup=_use(1))
        looks = (lambda cq, t: "？" not in t and "22" in t)
        seen, _, _ = self._run({"history": self.H, "check_q": {"text_md": "確かめ"}}, "答えは 22 で合ってますか？", llm, looks)
        self.assertEqual(seen, [("答えは 22 で合ってますか？", None)])
        self.assertNotIn("followup", llm.tasks())

    def test_check_question_is_offered(self):
        cq = {"id": "c1", "text_md": "B = [[3,1],[2,5]] の行列式を求めよ。", "answer_format": "number", "gold": {"type": "number"}}
        llm = FakeLLM(followup=_use(0))
        seen, resp, st = self._run({"history": self.H, "check_q": cq}, "行列式は 13 で合ってる？", llm)
        self.assertEqual(seen[0][0], "行列式は 13 で合ってる？" + FU.SEP_CQ + "B = [[3,1],[2,5]] の行列式を求めよ。")
        self.assertTrue(st["check_q"]["revealed"])  # 値がふつうの答えで出るので、採点で「正解」にしない
        self.assertTrue(resp["text_md"].startswith("（確かめの問題への答えとして答えます）"))

    def test_lead_line_is_not_touched_by_value_fixes(self):
        # 先頭の 1 行に写した前の発言の古い A を、本文の |A| の直しが名前の定義として拾わない（r22）
        # 前の発言の学生の主張（|A| = 5）が、先頭の 1 行の中で書きかえられて、学生の言葉として正しい値が出ることもない
        hist = _h((r"$A=\begin{pmatrix}1&2\\3&4\end{pmatrix}$ の行列式、$|A| = 5$ になったけど合ってる？", "…"))
        llm = FakeLLM(followup=_use(1))

        def fake_route(ctx, t):
            return ctx.response("answer", "説明です。")

        with mock.patch.dict(os.environ, {"TUTOR_FOLLOWUP": "1"}), \
                mock.patch.object(TT, "_route_text", side_effect=fake_route):
            resp, _ = TT.handle_turn({"history": hist}, {"text": "なんで違うの？"}, deps(llm))
        self.assertTrue(resp["text_md"].startswith("（前の「"))
        self.assertIn("|A| = 5", resp["text_md"].split("\n\n")[0])

    def test_check_question_without_data_is_not_offered(self):
        cq = {"id": "e1", "text_md": "解けたら、下の欄に答えを入れてください。", "answer_format": "number", "gold": {"type": "number"}}
        llm = FakeLLM(followup=_use(0))
        seen, _, st = self._run({"history": self.H, "check_q": cq}, "これで合ってる？", llm)
        self.assertNotIn("[0]", llm.calls[0]["kwargs"]["messages"][1]["content"])
        self.assertEqual(seen, [("これで合ってる？", None)])
        self.assertFalse(st["check_q"].get("revealed"))

    def test_said_survives_a_clarify_question(self):
        # つないだ質問で聞き返したあと、選択肢を選んで答える往復でも、学生の答えを読むコードは今の発言そのもの（r21）
        ctx = TT.Ctx({"history": self.H}, deps(FakeLLM()))
        ctx.said = "x=1 で合ってる？"
        with mock.patch.object(TT, "_answer", side_effect=lambda c, *a, **k: c.response("answer", c.said or "")):
            ctx.state["pending"] = {"type": "clarify", "question": "q", "topic": "t", "options": [{"id": "o1", "label": "意味", "goal": "concept"}], "said": ctx.said}
            ctx2 = TT.Ctx(ctx.state, deps(FakeLLM()))
            resp = TT._handle_choice(ctx2, "o1", "")
        self.assertEqual(resp["text_md"], "x=1 で合ってる？")

    def test_grid_matrix_is_recorded(self):
        self.assertEqual(TT._grid_text([[1, 2], [3, -4]]), "[[1,2],[3,-4]]")
        self.assertEqual(TT._grid_text({"name": "A", "rows": [[1, 2], [3, -4]], "operation": "inverse"}), "[[1,2],[3,-4]]")  # 画面の送り方
        self.assertEqual(TT._grid_text({"name": "A"}), "[matrix]")
        self.assertEqual(TT._grid_text([[1, 2], [3]]), "[matrix]")
        self.assertEqual(TT._grid_text(5), "[matrix]")


class RemarkClaimsTests(unittest.TestCase):
    def test_claim_marks_follow_the_student_words(self):
        ctx = TT.Ctx({}, deps(FakeLLM()))
        plan = {"done": [{"tool": "matrix_expr", "student_claim": False}, {"tool": "matrix_expr", "student_claim": True}]}
        with mock.patch.object(TT.PL, "restates_claim", side_effect=lambda d, t: t == "P^-1 Q を計算したら [[1,0],[0,1]] になった"):
            TT._remark_claims(ctx, plan)  # つないでいなければ、計画の印のまま
            self.assertEqual([d["student_claim"] for d in plan["done"]], [False, True])
            ctx.said = "P^-1 Q を計算したら [[1,0],[0,1]] になった"
            TT._remark_claims(ctx, plan)
            self.assertEqual([d["student_claim"] for d in plan["done"]], [True, True])
            plan = {"done": [{"tool": "matrix_expr", "student_claim": True}]}
            ctx.said = "なんで？"
            TT._remark_claims(ctx, plan)  # つないだ質問で付いた印は外さない（r18）
        self.assertEqual([d["student_claim"] for d in plan["done"]], [True])


if __name__ == "__main__":
    unittest.main()
