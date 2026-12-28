# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed
"""Run a Flet component's body without a page, children included.

Enough for views whose first render needs no page: it returns what would be
drawn and the hooks each component registered.
"""
from __future__ import annotations

import dataclasses

from flet.components.component import Component, Renderer


def render(view, *args, **kwargs):
    """``(controls, hooks)`` of one first render of ``view(*args)``."""
    renderer = Renderer()
    controls, hooks = [], []

    def walk(node):
        if isinstance(node, (list, tuple)):
            for child in node:
                walk(child)
            return
        if isinstance(node, Component):
            with renderer.with_context(), renderer._Frame(renderer, node):
                body = node.fn(*node.args, **node.kwargs)
            hooks.extend(node._state.hooks)
            walk(body)
            return
        if not dataclasses.is_dataclass(node):
            return
        controls.append(node)
        for name in ("content", "controls"):
            walk(getattr(node, name, None))

    walk(renderer.render(lambda: view(*args, **kwargs)))
    return controls, hooks


def texts(controls) -> list[str]:
    """Every string shown: Text values and button labels."""
    found = []
    for control in controls:
        for name in ("value", "content"):
            value = getattr(control, name, None)
            if isinstance(value, str):
                found.append(value)
    return found
