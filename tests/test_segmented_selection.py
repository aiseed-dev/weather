# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed
"""SegmentedButton handlers must cope with ``selected`` being a set.

Flet 1.2 sends the user's choice back as a ``set``, so ``selected[0]``
raises TypeError and the 図 / 動く地図 switch stops working. Nothing fails
until someone clicks, so call every handler the app defines with the value
the client would send.
"""
from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

SRC = Path(__file__).resolve().parents[1] / "src" / "aiseed_weather"


def _handlers() -> list[tuple[str, ast.Lambda]]:
    found = []
    for path in sorted(SRC.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "SegmentedButton"):
                continue
            for kw in node.keywords:
                if kw.arg == "on_change":
                    where = f"{path.relative_to(SRC)}:{kw.value.lineno}"
                    assert isinstance(kw.value, ast.Lambda), f"{where}: not testable here"
                    found.append((where, kw.value))
    return found


def test_segmented_button_handlers_read_a_set():
    handlers = _handlers()
    assert handlers, "no SegmentedButton found; update this test"
    for where, node in handlers:
        got = []
        names = {n.id for n in ast.walk(node.body) if isinstance(n, ast.Name)}
        scope = {name: got.append for name in names - {"next", "iter"}}
        handler = eval(compile(ast.Expression(node), where, "eval"), scope)
        handler(SimpleNamespace(control=SimpleNamespace(selected={"gpu"})))
        assert got == ["gpu"], where
