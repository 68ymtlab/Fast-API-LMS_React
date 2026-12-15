"""補足の図（事前に作って点検した図）のテスト。偽の LLM・作り物の塊と図（教科書の文ではない）。"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

CORE_DIR = Path(__file__).resolve().parents[1] / "core"
sys.path.insert(0, str(CORE_DIR))
os.environ.setdefault("TUTOR_CLAIM_CHECK", "0")
os.environ.setdefault("TUTOR_THINK_ANSWER", "0")

from test_qa_flow import ANSWERS, U, Searcher, _aj  # noqa: E402
from test_v2_turn import FakeLLM, classify_json, deps  # noqa: E402
from v2 import auxfig as AX  # noqa: E402
from v2 import cite, units  # noqa: E402
from v2.llm import LLM  # noqa: E402
from v2.turn import handle_turn  # noqa: E402

FIGS = {"figures": {
    "S91-1": {"uids": ["Q1"], "title": "題 TTT", "look": "見る所 LLL", "draws": "描くもの DDD", "caution": "注意 CCC"},
    "S92-1": {"uids": ["Q1", "Q2"], "title": "二つ目", "look": "", "draws": "", "caution": ""},
    "S93-1": {"uids": ["Q2"], "title": "HTML が無い図", "look": "", "draws": "", "caution": ""},
    "../x": {"uids": ["Q2"], "title": "id の形が違う", "look": "", "draws": "", "caution": ""},
    "S94-1": {"uids": ["Q3"], "title": "数値の検査の記録が無い図", "look": "", "draws": "", "caution": ""},
    "S95-1": {"uids": ["Q4"], "title": "検査のあとで書きかわった図", "look": "", "draws": "", "caution": ""},
}}


class _Dir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "html").mkdir()
        (root / "anchors.json").write_text(json.dumps(FIGS, ensure_ascii=False), encoding="utf-8")
        for fid in ("S91-1", "S92-1", "S94-1", "S95-1"):
            (root / "html" / f"{fid}.html").write_text(f"<!doctype html><p>fig {fid}</p>", encoding="utf-8")
        sha = lambda fid: hashlib.sha256((root / "html" / f"{fid}.html").read_bytes()).hexdigest()  # noqa: E731
        # S94-1 は検査の記録が無い。S95-1 は検査のあとで HTML が書きかわった（sha256 が合わない）
        (root / "checked.json").write_text(json.dumps({"figures": {"S91-1": {"sha256": sha("S91-1")}, "S92-1": {"sha256": sha("S92-1")},
                                                                   "S95-1": {"sha256": "0" * 64}}}), encoding="utf-8")
        self.env = mock.patch.dict(os.environ, {"TUTOR_AUX_FIGS": "1", "TUTOR_AUX_FIGS_DIR": self.tmp.name})
        self.env.start()
        AX.reload()

    def tearDown(self):
        self.env.stop()
        AX.reload()
        self.tmp.cleanup()


class PickTests(_Dir):
    def test_first_used_unit_with_a_figure_wins_and_a_unit_maps_to_one_figure(self):
        self.assertEqual(AX.pick(["Q9", "Q1", "Q2"])["id"], "S91-1")
        self.assertEqual(AX.pick(["Q2"])["id"], "S92-1")  # S93-1 は HTML が無いので使わない
        self.assertIsNone(AX.pick(["Q9"]))

    def test_only_figures_that_passed_the_numeric_checks_unchanged_are_used(self):
        self.assertIsNone(AX.pick(["Q3"]))  # 記録が無い
        self.assertIsNone(AX.pick(["Q4"]))  # 検査のあとで中身が変わった
        self.assertIsNone(AX.html_path("S94-1"))
        self.assertIsNone(AX.html_path("S95-1"))
        os.remove(os.path.join(self.tmp.name, "checked.json"))  # 記録そのものが無ければ、どの図も出さない
        AX.reload()
        self.assertIsNone(AX.pick(["Q1"]))

    def test_hidden_or_already_shown_figures_are_not_picked(self):
        self.assertIsNone(AX.pick(["Q1"], hidden={"S91-1"}))
        self.assertIsNone(AX.pick(["Q1"], shown=["S91-1"]))

    def test_html_path_only_for_known_well_formed_ids(self):
        self.assertTrue(AX.html_path("S91-1").is_file())
        for bad in ("S93-1", "S99-1", "../x", "S91-1/../../anchors", "", "S91-1.html"):
            self.assertIsNone(AX.html_path(bad))

    def test_missing_table_means_no_figures(self):
        with mock.patch.dict(os.environ, {"TUTOR_AUX_FIGS_DIR": self.tmp.name + "/none"}):
            AX.reload()
            self.assertIsNone(AX.pick(["Q1"]))

    def test_public_does_not_expose_units_or_gate_text(self):
        self.assertEqual(AX.public(AX.pick(["Q1"])),
                         {"id": "S91-1", "kind": "aux", "title": "題 TTT", "look": "見る所 LLL", "caution": "注意 CCC"})


class GateTests(unittest.TestCase):
    FIG = {"id": "S91-1", "title": "題", "look": "見る所", "draws": "描くもの"}

    def _gate(self, out):
        return AX.gate(LLM(client=FakeLLM(fig_gate=out), model="m"), "質問 QQQ", self.FIG)

    def test_only_an_explicit_yes_passes(self):
        self.assertTrue(self._gate('{"asks": "a", "shows": "b", "fit": "yes"}')[0])
        self.assertFalse(self._gate('{"asks": "a", "shows": "b", "fit": "no"}')[0])
        self.assertFalse(self._gate("読めない出力")[0])
        self.assertFalse(self._gate('{"fit": "maybe"}')[0])

    def test_gate_sees_question_and_figure_description(self):
        fake = FakeLLM(fig_gate='{"asks": "a", "shows": "b", "fit": "no"}')
        AX.gate(LLM(client=fake, model="m"), "質問 QQQ", self.FIG)
        user = fake.calls[0]["kwargs"]["messages"][1]["content"]
        for part in ("質問 QQQ", "題", "見る所", "描くもの"):
            self.assertIn(part, user)


@mock.patch.dict(os.environ, {"TUTOR_FLOW": "qa", "TUTOR_PLAN": "0", "TUTOR_VERIFY": "0", "TUTOR_VERDICT": "0",
                              "TUTOR_CONTRAST": "0", "TUTOR_STRICT_ANSWER": "0"})
class TurnTests(_Dir):
    def setUp(self):
        super().setUp()
        units.set_data(U)
        cite.set_index({"entities": {}, "labels": []})

    def tearDown(self):
        units.set_data(None)
        cite.set_index(None)
        super().tearDown()

    def _turn(self, gate, prefs=None, state=None):
        llm = FakeLLM(classify=classify_json(goal="reason", search_query="テスト"), answerable=_aj("full"),
                      qa_subs=json.dumps({"subs": [{"ask": 1, "q": "小問1"}]}, ensure_ascii=False),
                      concept_terms='{"terms": []}', **({"fig_gate": gate} if gate is not None else {}))
        with mock.patch("v2.thinkcall.json_obj", return_value=ANSWERS), mock.patch("v2.thinkcall.text", return_value="BBB です。"):
            resp, st = handle_turn(state or {}, {"text": "定理9.1 はなぜ成り立つ？", "prefs": prefs or {}}, deps(llm, Searcher()))
        return resp, st, llm

    def _aux(self, resp):
        return [f for f in resp["figures"] if f.get("kind") == "aux"]

    def test_yes_offers_one_figure_outside_the_answer_text(self):
        resp, st, _ = self._turn('{"asks": "a", "shows": "b", "fit": "yes"}')
        self.assertEqual(self._aux(resp), [{"id": "S91-1", "kind": "aux", "title": "題 TTT", "look": "見る所 LLL", "caution": "注意 CCC"}])
        self.assertNotIn("S91-1", resp["text_md"])
        self.assertNotIn("題 TTT", resp["text_md"])
        self.assertEqual([b for b in resp["blocks"] if b["kind"] == "aux_figure"],
                         [{"kind": "aux_figure", "md": "", "fig": "S91-1", "verified": False, "source": "pregen"}])
        self.assertEqual(resp["debug"]["qa"]["aux_figure"]["shown"], True)
        self.assertIn("aux|S91-1", st["shown_figs"])

    def test_no_or_unreadable_or_failed_gate_offers_nothing_and_the_answer_still_returns(self):
        for gate in ('{"asks": "a", "shows": "b", "fit": "no"}', "読めない", RuntimeError("down")):
            resp, _, _ = self._turn(gate)
            self.assertEqual(resp["kind"], "answer")
            self.assertEqual(self._aux(resp), [])
            self.assertFalse(resp["debug"]["qa"]["aux_figure"]["shown"])
            self.assertFalse([b for b in resp["blocks"] if b["kind"] == "aux_figure"])

    def test_switch_off_makes_no_gate_call(self):
        with mock.patch.dict(os.environ, {"TUTOR_AUX_FIGS": ""}):
            resp, _, llm = self._turn(None)  # fig_gate を呼べば FakeLLM が落ちる
        self.assertEqual(self._aux(resp), [])
        self.assertNotIn("fig_gate", llm.tasks())
        self.assertNotIn("aux_figure", resp["debug"]["qa"])

    def test_student_settings_are_respected(self):
        for prefs in ({"inline_figures": False}, {"hidden_figures": ["S91-1"]}):
            resp, _, llm = self._turn(None, prefs=prefs)
            self.assertEqual(self._aux(resp), [])
            self.assertNotIn("fig_gate", llm.tasks())

    def test_same_figure_is_not_offered_twice_in_a_conversation(self):
        resp, _, llm = self._turn(None, state={"shown_figs": ["aux|S91-1"]})
        self.assertEqual(self._aux(resp), [])
        self.assertNotIn("fig_gate", llm.tasks())


class ShippedDataTests(unittest.TestCase):
    """実物のデータ（data/auxfigs）：検査の記録が、今の図の中身と合っていること（図を書きかえたら tests_auxfigs/run.py を走らせ直す）。"""

    ROOT = Path(__file__).resolve().parents[1] / "data" / "auxfigs"

    @unittest.skipUnless((ROOT / "checked.json").is_file(), "data/auxfigs/checked.json が無い")
    def test_recorded_hashes_match_the_figure_files(self):
        checked = json.loads((self.ROOT / "checked.json").read_text(encoding="utf-8"))["figures"]
        stale = [fid for fid, e in checked.items()
                 if not (self.ROOT / "html" / f"{fid}.html").is_file()
                 or hashlib.sha256((self.ROOT / "html" / f"{fid}.html").read_bytes()).hexdigest() != e.get("sha256")]
        self.assertEqual(stale, [], "検査のあとで書きかわった図がある（tests_auxfigs/run.py を走らせ直す）")

    @unittest.skipUnless((ROOT / "checked.json").is_file(), "data/auxfigs/checked.json が無い")
    def test_every_figure_in_the_table_has_passed_and_been_mutation_checked(self):
        checked = json.loads((self.ROOT / "checked.json").read_text(encoding="utf-8"))["figures"]
        table = json.loads((self.ROOT / "anchors.json").read_text(encoding="utf-8"))["figures"]
        self.assertEqual(sorted(set(table) - set(checked)), [], "数値の検査に通っていない図が対応表にある（その図は出ない）")
        weak = [fid for fid, e in checked.items() if not e.get("mutations") or e.get("mutations_survived")]
        self.assertEqual(weak, [], "壊して確かめていない、または壊しても落ちなかった検査がある（run.py --mutate）")


if __name__ == "__main__":
    unittest.main()
