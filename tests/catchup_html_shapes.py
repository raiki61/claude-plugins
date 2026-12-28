"""catchup の HTML のページの試験の部品: AI が書くフィールドの検査（catchup_fields・catchup_figure）と、ページの JS が読む形
（catchup_pagetypes。ここから JS の側の型を作る）が、同じ名前のフィールドを持つか。片方だけに足すと、検査を通ったフィールドを JS が知らないか、
JS が読むフィールドを AI が書けない。"""
from __future__ import annotations

import re
import unittest
from collections.abc import Mapping

from catchup_html_fixtures import fields
import catchup_figure
import catchup_html
import catchup_pagetypes as shapes

# 検査が、どのオブジェクトでも知らないと言うフィールドを 1 つ足して、使えるフィールドの一覧を言わせる
Z = {"zz": 1}
UNKNOWN = re.compile(r"^(?:(\S+) に)?知らないフィールド zz（使えるフィールドは (.+)）$")
REF = {**Z, "path": "app/retry.py"}

# 図の外のフィールド（図のどの回でも同じ）: 場所 → 型
OUTSIDE: Mapping[str, type] = {
    "": shapes.PageFields, "terms[0]": shapes.Term, "points": shapes.Points, "points.items[0]": shapes.Point,
    "points.items[0].code[0]": shapes.PageCodeRef}
# 図の形ごと: 図と、その中の場所 → 型
FIGURES: Mapping[str, tuple[Mapping[str, object], Mapping[str, type]]] = {
    "graph": ({"nodes": [{**Z, "fields": [Z], "code": [REF]}], "edges": [{**Z, "code": [REF]}], "groups": [Z], "play": [Z, {"text": "2"}]}, {
        "figure": shapes.GraphFigure, "figure.nodes[0]": shapes.GraphNode, "figure.nodes[0].fields[0]": shapes.GraphField,
        "figure.nodes[0].code[0]": shapes.PageCodeRef, "figure.edges[0]": shapes.GraphEdge, "figure.edges[0].code[0]": shapes.PageCodeRef,
        "figure.groups[0]": shapes.Named, "figure.play[0]": shapes.GraphFrame}),
    "sequence": ({"actors": [Z, {"id": "b", "text": "b"}], "steps": [Z]}, {
        "figure": shapes.SequenceFigure, "figure.actors[0]": shapes.Named, "figure.steps[0]": shapes.SequenceStep}),
    "compare": ({"rows": [Z]}, {"figure": shapes.CompareFigure, "figure.rows[0]": shapes.CompareRow}),
    "screen": ({"items": [Z]}, {"figure": shapes.ScreenFigure, "figure.items[0]": shapes.ScreenItem}),
    "table": ({"columns": ["列"], "rows": [{**Z, "cells": [Z]}]}, {
        "figure": shapes.TableFigure, "figure.rows[0]": shapes.TableRow, "figure.rows[0].cells[0]": shapes.TableCell}),
    "steps": ({"lanes": [Z], "steps": [Z]}, {"figure": shapes.StepsFigure, "figure.lanes[0]": shapes.Named, "figure.steps[0]": shapes.Step}),
    "html": ({}, {"figure": shapes.HtmlFigure}),
}


def accepted(figure: Mapping[str, object]) -> dict[str, set[str]]:
    """検査が受けるフィールドの名前を、場所ごとに"""
    errs = catchup_html.validate_fields(fields(**Z, terms=[Z], points={**Z, "items": [{**Z, "code": [REF]}]}, figure=figure))
    return {m[1] or "": set(m[2].split("・")) for m in map(UNKNOWN.match, errs) if m}


def declared(shape: type) -> set[str]:
    """型の持つ鍵"""
    return {*getattr(shape, "__required_keys__"), *getattr(shape, "__optional_keys__")}


class ShapesTest(unittest.TestCase):
    def test_the_check_and_the_page_know_the_same_fields(self) -> None:
        self.assertEqual(set(FIGURES), set(catchup_figure.FIGURE_KINDS))
        for kind, (figure, places) in FIGURES.items():
            with self.subTest(kind=kind):
                self.assertEqual(accepted({**Z, "kind": kind, **figure}), {at: declared(shape) for at, shape in {**OUTSIDE, **places}.items()})
