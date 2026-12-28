# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""A button that opens a file (config.toml, the log) in the OS text editor."""

import logging
from pathlib import Path

import flet as ft

from aiseed_weather.models import user_settings

logger = logging.getLogger(__name__)


@ft.component
def OpenFileButton(path: Path, label: str = "設定ファイルを開く", flat: bool = False):
    """``flat`` draws a text button, for dialogs and banners."""
    open_error, set_open_error = ft.use_state("")

    def open_file(e):
        try:
            user_settings.open_in_text_editor(path)
            set_open_error("")
        except Exception as exc:
            logger.exception("Opening %s failed", path)
            set_open_error(f"開けませんでした: {type(exc).__name__}: {exc}")

    button_type = ft.TextButton if flat else ft.Button
    return ft.Column(
        tight=True, spacing=2,
        controls=[
            button_type(label, icon=ft.Icons.EDIT_NOTE, on_click=open_file),
            *([ft.Text(open_error, size=12, color=ft.Colors.RED)] if open_error else []),
        ],
    )
