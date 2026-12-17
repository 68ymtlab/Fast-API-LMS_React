"""PR #134 のレビュー（Codex）で見つかった問題の直し。

- v2 で 1 回保存すると、前の版で貯めた学習者プロフィール（理解度・目標・スタイル・既知の話題）が NULL・空で上書きされた
- 教科書の検索のリランカーが時間切れ・接続できないとき、原因を落として「内部エラー」になり、混雑・故障として扱えなかった
- 出典の本文（行の指定）が使うスクリプトがコンテナに無かった
- 監査した設定の確かめが、エンジン・検索の切り替えと大文字の値を見ていなかった
- 1 次変換の点の役割の確かめが、points と preimage が両方あるとき、計算と違う点を見ていた
- 教科書を開いたままの「この式の意味は？」で、どの式か分からないまま答えていた
- 振り返りで前回・全会話を選んでも、いまの会話だけで数えていた
- 考えている間に知らせが 110 秒途切れると、中継が「メンテナンス中」と出していた
- 正方でない表現行列で、元の点を求めると計算が落ちていた
"""
from __future__ import annotations

import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "core"), str(ROOT / "app")]

import verified_config as VC  # noqa: E402
from llm_errors import is_llm_unavailable, is_overload_signal  # noqa: E402
from store import TutorStore  # noqa: E402
from v2 import plan as PL  # noqa: E402
from v2 import units as UN  # noqa: E402


class _Row(dict):
    pass


class _Conn:
    def __init__(self):
        self.sql: list[tuple[str, tuple]] = []

    def execute(self, sql, args=()):
        self.sql.append((sql, args))
        conn = self

        class _R:
            def fetchone(self_inner):
                return _Row(m=0, id=7)

        return _R()

    def commit(self):
        conn = self  # noqa: F841


class _Pool:
    def __init__(self):
        self.conn = _Conn()

    @contextmanager
    def connection(self):
        yield self.conn


def _save(engine: str | None):
    s = TutorStore("postgresql://unused")
    s.pool = _Pool()
    turn = {"reply": "答え", "engine": engine} if engine else {"reply": "答え"}
    debug = {"learner_state": {}} if engine == "v2" else {"learner_state": {"understanding_level": "low", "goal": "g"}}
    s.record_turn_pair(conversation_id=3, student_id=5, student_text="質問", choice_id=None, turn=turn,
                       state={}, debug_state=debug, lesson_page_id=None, latency_ms=10, llm_model="m")
    return [q for q, _ in s.pool.conn.sql if "learner_profiles" in q]


class ProfileTests(unittest.TestCase):
    def test_v2_does_not_overwrite_the_old_profile(self):
        q = _save("v2")
        self.assertEqual(len(q), 1)
        for col in ("understanding_level", "goal", "style", "known_topics", "topic_level_log", "last_focus_concept"):
            self.assertNotIn(col, q[0])
        self.assertIn("turn_count = tutor.learner_profiles.turn_count + 1", q[0])
        self.assertIn("last_conversation_id = EXCLUDED.last_conversation_id", q[0])

    def test_old_engine_still_saves_the_profile(self):
        q = _save(None)
        self.assertIn("understanding_level = EXCLUDED.understanding_level", q[0])


class RerankTests(unittest.TestCase):
    def failing(self, exc):
        import deeprag_search as DS
        with mock.patch.object(DS, "_http_json_post", side_effect=exc):
            with self.assertRaises(RuntimeError) as cm:
                UN._vllm_rerank("固有値", ["a", "b"])
        return cm.exception

    def test_timeout_is_an_overload(self):
        self.assertTrue(is_overload_signal(self.failing(TimeoutError("timed out"))))

    def test_refused_is_unavailable_but_not_an_overload(self):
        e = self.failing(ConnectionRefusedError("refused"))
        self.assertTrue(is_llm_unavailable(e))
        self.assertFalse(is_overload_signal(e))


class ContainerTests(unittest.TestCase):
    def test_source_script_is_in_the_image_and_the_dev_mount(self):
        from v2 import source as SRC
        rel = Path("scripts") / "build_citation_index.py"
        self.assertTrue((ROOT / rel).exists())
        self.assertIn("COPY scripts/build_citation_index.py /app/scripts/build_citation_index.py",
                      (ROOT / "Dockerfile").read_text(encoding="utf-8"))
        self.assertIn("./tutor/scripts:/app/scripts:ro", (ROOT.parent / "docker-compose.yml").read_text(encoding="utf-8"))
        self.assertTrue(hasattr(SRC._scan_mod(), "scan_book"))


GOOD = {"TUTOR_FLOW": "qa", "TUTOR_THINK_ANSWER": "all", "TUTOR_REASONING_EFFORT": "low", "TUTOR_UNITS_FILE": __file__}


class VerifiedConfigTests(unittest.TestCase):
    def test_switches_that_change_the_behaviour_are_reported(self):
        for extra in ({"TUTOR_ENGINE": "legacy"}, {"TUTOR_ENGINE": "LEGACY"}, {"TUTOR_V2_RETRIEVER": "entities"},
                      {"TUTOR_THINK_ANSWER": "ALL"}):
            with self.subTest(extra):
                self.assertFalse(VC.snapshot(VC.VERIFIED_MODEL, {**GOOD, **extra})["verified"])

    def test_default_switches_are_fine(self):
        for extra in ({}, {"TUTOR_ENGINE": "v2"}, {"TUTOR_V2_RETRIEVER": "units"}):
            with self.subTest(extra):
                self.assertTrue(VC.snapshot(VC.VERIFIED_MODEL, {**GOOD, **extra})["verified"])


class _Judge:
    def __init__(self, point):
        self.point, self.users = point, []

    def json(self, name, system, user, **kw):
        self.users.append(user)
        return {"q_first": "", "calc_first": "", "order": "free", "q_point": "", "point": self.point}


class SetupRoleTests(unittest.TestCase):
    """transform は points があれば各点の像を計算する（preimage は使わない）。確かめも同じ点・同じ役割で見る。"""
    ARGS = {"matrix": [[1, 2], [1, 3]], "points": [[1, 0], [0, 1]], "preimage": [5, 6]}

    def check(self, point):
        j = _Judge(point)
        out = PL.setup_check(j, "質問", {"tool": "transform", "args": dict(self.ARGS)})
        return out, j.users[0]

    def test_points_are_judged_as_points_to_move(self):
        out, user = self.check("before")
        self.assertTrue(out["ok"])
        self.assertIn("[[1, 0], [0, 1]]", user)
        self.assertNotIn("[5, 6]", user)

    def test_points_used_where_the_question_gives_images_is_dropped(self):
        out, _ = self.check("after")
        self.assertFalse(out["ok"])



class PageReferenceTests(unittest.TestCase):
    P = {"title": "3.2 行列式の性質"}

    def ref(self, q, page=P, first=True):
        import v2_adapter as V
        return V.page_reference(q, page, first_turn=first)

    def test_an_item_on_the_page_is_asked_to_be_selected(self):
        for q in ("この式の意味は？", "ここで何をしてるの？", "この定理はなぜ成り立つ？"):
            with self.subTest(q):
                text, reply = self.ref(q)
                self.assertEqual(text, q)
                self.assertIn("選んで", reply)
        self.assertIn("図の番号", self.ref("上の図は何を表してる？")[1])

    def test_the_whole_page_is_named(self):
        self.assertEqual(self.ref("このページの要点は？"), ("教科書の「3.2 行列式の性質」の要点は？", None))

    def test_left_alone(self):
        for q, page, first in (("「|A|=0」について。この式の意味は？", self.P, True),   # 選んで引用した
                               ("この行列 [[1,2],[3,4]] の逆行列は？", self.P, True),      # 質問に数がある
                               ("固有値って何？", self.P, True),
                               ("この式の意味は？", self.P, False),                       # 会話の続き（前の回答を指す）
                               ("この式の意味は？", None, True)):                         # ページを開いていない
            with self.subTest(q):
                self.assertEqual(self.ref(q, page, first), (q, None))

    def test_the_session_answers_without_calling_v2(self):
        import v2_adapter as V
        s = V.V2Session()
        s.page_context = self.P
        with mock.patch.object(V, "_v2") as v2:
            turn = s.handle_turn("この式の意味は？")
        v2.return_value.handle_turn.assert_not_called()
        self.assertIn("選んで", turn["reply"])
        self.assertEqual(s.v2_state, {})


class ReviewSummaryTests(unittest.TestCase):
    TURNS = [{"role": "student", "text": "固有値とは？"}, {"role": "tutor", "knowledge_mode": "textbook"},
             {"role": "student", "text": "量子力学での使い方は？"}, {"role": "tutor", "knowledge_mode": "general"},
             {"role": "student", "text": "対角化の条件は？"}, {"role": "tutor", "knowledge_mode": "partial"}]

    def test_counts_and_gaps_come_from_the_chosen_turns(self):
        import v2_adapter as V
        s = V.V2Session()  # いまの会話は空
        out = s.summarize_weak_points(turns=self.TURNS, scope="all")
        self.assertIn("これまでの会話では 3 回質問しました。", out)
        self.assertIn("- 量子力学での使い方は？", out)
        self.assertIn("- 対角化の条件は？", out)
        self.assertNotIn("固有値とは？", out)
        self.assertIn("前回の会話には、まだ質問がありません。", s.summarize_weak_points(turns=[], scope="previous"))

    def test_without_turns_uses_the_current_state(self):
        import v2_adapter as V
        s = V.V2Session()
        s.v2_state = {"turn": 2, "gaps": [{"question": "Q"}]}
        self.assertIn("この会話では 2 回", s.summarize_weak_points())


class StreamPingTests(unittest.TestCase):
    def test_the_stream_sends_pings_while_waiting(self):
        import main as M
        self.assertLess(M.STREAM_PING_SEC, 110)  # 中継（backend）の読み取りの時間切れより短く
        src = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
        self.assertIn('ev = {"type": "ping"}', src)

    def test_the_backend_reports_a_stall_as_a_timeout(self):
        src = (ROOT.parent / "backend" / "api" / "routers" / "tutor_router.py").read_text(encoding="utf-8")
        i = src.index("except httpx.ReadTimeout:\n            # チューターは 15 秒ごとに ping")
        self.assertIn('"code": "timeout"', src[i:i + 500])


class RectPreimageTests(unittest.TestCase):
    def run_tool(self, matrix, target):
        from v2 import calc_tools as CTL
        return CTL.run({"tool": "transform", "args": {"matrix": matrix, "preimage": target}})

    def test_unique(self):
        out = self.run_tool([[1, 0], [0, 1], [1, 1]], [2, 3, 5])   # ℝ² → ℝ³、列は独立
        self.assertTrue(out.ok)
        self.assertIn("(2, 3)", out.answer)

    def test_none(self):
        out = self.run_tool([[1, 0], [0, 1], [1, 1]], [2, 3, 4])
        self.assertIn("ありません", out.answer)

    def test_infinitely_many(self):
        out = self.run_tool([[1, 1, 0], [0, 0, 1]], [2, 3])      # ℝ³ → ℝ²
        self.assertIn("無数", out.answer)


class PointAsPreimageTests(unittest.TestCase):
    """3×2 の行列で「(2,3,5) に移る点」を、計画が point に入れたときに preimage に直す（形と言い回しの両方が合うときだけ）。"""
    M = [[1, 0], [0, 1], [1, 1]]

    def calc(self, point, matrix=None):
        return {"tool": "transform", "args": {"sequence": [], "point": point, "points": None,
                                               "matrix": matrix or self.M, "preimage": None}}

    def test_swapped_when_after_wording(self):
        from v2 import plan
        q = "行列 [[1,0],[0,1],[1,1]] の表す 1 次変換で (2,3,5) に移る点は？"
        out = plan.execute({"calcs": [self.calc([2, 3, 5])]}, q)
        self.assertEqual(len(out["done"]), 1, out["rejected"])
        self.assertIn("(2, 3)", out["done"][0]["result"].answer)
        self.assertTrue(out["done"][0].get("point_as_preimage"))

    def test_none_when_no_point(self):
        from v2 import plan
        q = "行列 [[1,0],[0,1],[1,1]] の表す 1 次変換で (2,3,4) に移る点は？"
        out = plan.execute({"calcs": [self.calc([2, 3, 4])]}, q)
        self.assertEqual(len(out["done"]), 1, out["rejected"])
        self.assertIn("ありません", out["done"][0]["result"].answer)

    def test_kept_when_image_wording(self):
        from v2 import plan
        c = self.calc([2, 3, 5])
        self.assertIs(plan.point_as_preimage(c, "行列 [[1,0],[0,1],[1,1]] で点 (2,3,5) の像は？"), c)

    def test_kept_when_shape_fits(self):
        from v2 import plan
        c = self.calc([2, 3])
        self.assertIs(plan.point_as_preimage(c, "行列 [[1,0],[0,1],[1,1]] で (2,3) に移る点は？"), c)

    def test_kept_for_square(self):
        from v2 import plan
        c = self.calc([4, 1], [[2, 1], [1, 3]])
        self.assertIs(plan.point_as_preimage(c, "行列 [[2,1],[1,3]] で (4,1) に移る点は？"), c)


class PreimageMatchFollowsJudgeTests(unittest.TestCase):
    """移したあとの点として計算し直した計算も、判定の結果どおりに使う（判定の「別の量」を言い回しで上書きする決まりは外した）。"""

    class _Judge:
        def __init__(self, same):
            self.same = same

        def json(self, *a, **k):
            return {"checks": [{"asked": "(2,3,5) に移る点", "calc": 1, "computed": "像が (2, 3, 5) になる元の点",
                                "skipped": False, "same": self.same, "part": False}]}

    def run_match(self, ask, same):
        from v2 import calc_tools as CTL
        from v2 import plan
        c = {"tool": "transform", "args": {"sequence": [], "point": None, "points": None,
                                           "matrix": [[1, 0], [0, 1], [1, 1]], "preimage": [2, 3, 5]}}
        d = {**c, "result": CTL.run(c), "point_as_preimage": True}
        return plan.match(self._Judge(same), ask, [{"text": ask, "kind": "compute"}], [d])["answers"]

    def test_judged_same_is_used(self):
        self.assertEqual(self.run_match("A = [[1,0],[0,1],[1,1]]、A の表す 1 次変換で (2,3,5) に移る点", True), [1])

    def test_judged_other_is_not_overridden(self):
        self.assertEqual(self.run_match("A = [[1,0],[0,1],[1,1]]、A の表す 1 次変換で (2,3,5) に移る点", False), [0])
        self.assertEqual(self.run_match("f で変換した点を g で変換すると (2,3,5) になる点", False), [0])
        self.assertEqual(self.run_match("A^{-1} で (2,3,5) に移る点", False), [0])


if __name__ == "__main__":
    unittest.main()
