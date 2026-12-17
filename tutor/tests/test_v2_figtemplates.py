"""テンプレートで描く図：SVG として正しいか、図の中の位置が計算結果と合うか。"""
from __future__ import annotations

import math
import re
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from calc.engine import compute_direct  # noqa: E402
from calc.schema import ExtractedProblem as EP  # noqa: E402
from v2 import figtemplates as FT  # noqa: E402

NS = "{http://www.w3.org/2000/svg}"


def parse(svg: str):
    return ET.fromstring(svg)


class SvgValidTests(unittest.TestCase):
    def test_every_variant_is_valid_svg_with_alt(self):
        A = [["1", "1"], ["4", "1"]]
        r = compute_direct(EP(operation="eigen", matrices={"A": A}))
        eigs = [(l, tuple(v[0])) for l, v in r.structured["eigenvectors"].items()]
        figs = [FT.solve_lines([("1", "1", "3"), ("1", "-1", "1")], "unique", ("2", "1"), v, [("1", "0", "2"), ("0", "1", "1")])
                for v in FT.VARIANTS["solve_lines"]]
        figs += [FT.eigen(A, eigs, v) for v in FT.VARIANTS["eigen"]]
        figs += [FT.linmap([["2", "1"], ["1", "2"]], v) for v in FT.VARIANTS["linmap"]]
        for f in figs:
            root = parse(f["svg"])
            self.assertEqual(root.tag, NS + "svg", f["variant"])
            self.assertTrue(root.get("aria-label"), f["variant"])
            self.assertTrue(f["alt"])


class GeometryTests(unittest.TestCase):
    def test_solution_point_on_both_lines(self):
        p = FT.Panel(0, 0, 300, 300, 4)
        e1, e2, sol = (1, 1, 3), (1, -1, 1), (2, 1)
        for a, b, c in (e1, e2):
            self.assertAlmostEqual(a * sol[0] + b * sol[1], c)
        f = FT.solve_lines([("1", "1", "3"), ("1", "-1", "1")], "unique", ("2", "1"), "minimal")
        root = parse(f["svg"])
        dots = [(float(c.get("cx")), float(c.get("cy"))) for c in root.iter(NS + "circle")]
        q = FT.Panel(10, 34, 340, 290, 4.0).px(*sol)
        self.assertTrue(any(abs(d[0] - q[0]) < 0.2 and abs(d[1] - q[1]) < 0.2 for d in dots))

    def test_eigen_arrow_is_lambda_times_x(self):
        A = [[1, 1], [4, 1]]
        for lam, v in [(3, (1, 2)), (-1, (1, -2))]:
            Av = FT._apply(A, v)
            self.assertAlmostEqual(Av[0], lam * v[0])
            self.assertAlmostEqual(Av[1], lam * v[1])

    def test_parallelogram_area_is_det(self):
        M = [[2, 1], [1, 2]]
        pts = [FT._apply(M, q) for q in [(0, 0), (1, 0), (1, 1), (0, 1)]]
        area = 0.5 * abs(sum(pts[i][0] * pts[(i + 1) % 4][1] - pts[(i + 1) % 4][0] * pts[i][1] for i in range(4)))
        self.assertAlmostEqual(area, abs(FT._det(M)))

    def test_eq_text(self):
        self.assertEqual(FT.eq_text(1, 1, 3), "x + y = 3")
        self.assertEqual(FT.eq_text(1, -1, 1), "x − y = 1")
        self.assertEqual(FT.eq_text(2, 2, 3), "2x + 2y = 3")
        self.assertEqual(FT.eq_text(0, 1, 1), "y = 1")
        self.assertEqual(FT.eq_text(1, 0, 2), "x = 2")
        self.assertEqual(FT.eq_text(0, 0, 1), "0x + 0y = 1")
        self.assertEqual(FT.eq_text(0, 0, 0), "0x + 0y = 0")


if __name__ == "__main__":
    unittest.main()
