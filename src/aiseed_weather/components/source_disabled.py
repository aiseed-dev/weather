# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""What a view shows when config.toml turns its data source off.

It only says so and offers the config file: nothing is fetched, and no
source is suggested (see the `first-run-setup` skill).
"""

import flet as ft

from aiseed_weather.components.open_file_button import OpenFileButton
from aiseed_weather.models import user_settings

_NOWCAST_NOTE = "気象庁のナウキャストと観測は、このまま使えます。"


@ft.component
def SourceDisabled(title: str, lines: tuple[str, ...]):
    return ft.Container(
        expand=True,
        padding=24,
        alignment=ft.Alignment.CENTER,
        content=ft.Column(
            tight=True, spacing=12,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                ft.Text(title, size=18, weight=ft.FontWeight.BOLD),
                *[ft.Text(line, text_align=ft.TextAlign.CENTER) for line in lines],
                OpenFileButton(user_settings.config_path()),
                ft.Text(
                    _NOWCAST_NOTE, color=ft.Colors.GREY,
                    text_align=ft.TextAlign.CENTER,
                ),
            ],
        ),
    )
