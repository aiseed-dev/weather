# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

import logging
from dataclasses import dataclass, field
from typing import Callable

import flet as ft

from aiseed_weather.components.about_button import AboutButton
from aiseed_weather.components.map_view import MapView
from aiseed_weather.components.observation_view import ObservationView
from aiseed_weather.components.open_file_button import OpenFileButton
from aiseed_weather.components.point_forecast_view import PointForecastView
from aiseed_weather.components.radar_view import RadarView
from aiseed_weather.components.usage_notice import UsageNotice
from aiseed_weather.models import user_settings
from aiseed_weather.models.user_settings import LoadResult
from aiseed_weather.services import usage_report

logger = logging.getLogger(__name__)


# Path → tab index mapping used by both the NavigationBar (active tab
# highlight) and the Route table. "/" is the point-forecast view — the
# user picked it as the natural landing page once the 地点 tab was
# wired up, since most sessions start with 'what is the weather here
# in the next few days vs climatology?' before zooming out to the
# synoptic map. The map view moves to /map; the radar / nowcast tab
# stays at /radar.
#
# /obs holds JMA observations: the latest AMeDAS snapshot and the daily
# records since 1880 that the 個人開発気象統計 site redistributes. The
# site keeps observations only; anything a user would explore freely
# (any day, period, threshold) and turn into a figure lives here.
_NAV_PATHS: tuple[str, ...] = ("/", "/map", "/radar", "/obs")


@ft.observable
@dataclass
class FetchSession:
    """Reactive GPV fetch lifecycle state.

    Owned by App (so a running download survives tab navigation) and
    shared with MapView + AppShell as the single source of truth.
    Mutating a field — ``session.running = True`` — notifies every
    component that read it; the @ft.observable decorator hooks into
    ft.use_state's auto-subscription machinery.

    Side-effect plumbing (the asyncio Task and its cancel_event) is
    deliberately NOT here: it isn't UI state and shouldn't trigger
    re-renders. It lives in a separate ft.use_ref next to the session.
    """

    running: bool = False
    # Per-frame fetch items: pip install-style detailed view (status
    # icon + label + size + duration). Each item is a dict:
    #   {"step": int, "param": str, "stitched": bool,
    #    "status": "pending"|"checking"|"downloading"|"done"|"cached"
    #              |"failed"|"cancelled",
    #    "size_bytes": int|None, "duration_s": float|None}
    items: list = field(default_factory=list)
    progress: dict = field(
        default_factory=lambda: {"done": 0, "total": 0},
    )
    status_text: str = ""


@dataclass(frozen=True)
class FetchController:
    """Bundle the reactive session + non-reactive task ref + stop fn.

    Threaded through props instead of three separate args. Inert wrapper
    — only the ``session`` field is observable; ``task_ref`` is a plain
    MutableRef and ``stop`` is a closure.
    """

    session: FetchSession
    # ft.MutableRef is the return type of ft.use_ref but isn't re-
    # exported at the top level in Flet 0.85. ``Any`` keeps the
    # annotation honest without leaking the internal import path.
    task_ref: object
    stop: Callable[[], None]


@ft.component
def App():
    # Config is read once at startup. Editing the TOML and restarting is
    # the only way to change sources — see the `first-run-setup` skill.
    result, _ = ft.use_state(user_settings.load_or_init())

    # Read before the effect below records it, so the banner shows on the
    # one start where an existing config.toml has not been told yet.
    show_usage_notice, _ = ft.use_state(
        lambda: result.status == "ok" and usage_report.notice_due(result.settings),
    )

    # The one thing the app sends at startup: a once-a-day usage note
    # (see services/usage_report). It fetches nothing and runs after the
    # first paint. The run that created config.toml and the run that shows
    # the notice send nothing: the user has not read the notice yet.
    def _start_usage_report():
        if result.status == "ok":
            ft.context.page.run_task(usage_report.start, result.settings)
    ft.use_effect(_start_usage_report, [])

    # ──────────────────────────────────────────────────────────
    # App-level GPV fetch session.
    #
    # Owned here (not in MapView) so the running download survives
    # tab navigation. MapView kicks off fetches but the lifecycle
    # lives at App scope; the bottom panel + Stop button stay
    # reachable from any tab.
    # ──────────────────────────────────────────────────────────
    # use_state on an Observable auto-attaches the component to the
    # observable's subscription list, so field mutations trigger a
    # re-render here. The setter is unused — we never wholesale-replace
    # the session, only mutate its fields.
    session, _ = ft.use_state(lambda: FetchSession())
    # Task + cancel_event are not reactive: re-rendering on a task
    # handle swap would be noise. ft.use_ref is the proper
    # non-reactive holder.
    task_ref = ft.use_ref(lambda: {"task": None, "cancel_event": None})

    def stop_fetch():
        ev = task_ref.current.get("cancel_event")
        if ev is not None:
            ev.set()
        task = task_ref.current.get("task")
        if task is not None and not task.done():
            task.cancel()
        task_ref.current["task"] = None
        task_ref.current["cancel_event"] = None
        session.running = False
        session.status_text = ""

    controller = FetchController(
        session=session, task_ref=task_ref, stop=stop_fetch,
    )

    if result.status != "ok":
        return ft.SafeArea(
            expand=True, content=ConfigStatusPanel(result=result),
        )

    settings = result.settings

    # Route component wrappers. ft.Route invokes `component` with no
    # arguments, so a closure is the canonical way to inject settings
    # and the shared fetch controller.
    def render_shell():
        return AppShell(
            settings=settings, fetch=controller,
            usage_notice=show_usage_notice,
        )

    def render_map():
        return MapView(settings=settings, fetch=controller)

    def render_radar():
        return RadarView(settings=settings)

    def render_points():
        return PointForecastView(settings=settings)

    def render_observations():
        return ObservationView(settings=settings)

    return ft.Router(
        routes=[
            ft.Route(
                component=render_shell,
                outlet=True,
                children=[
                    # Index = 地点 (point forecast). See _NAV_PATHS
                    # for why the landing page is point-forecast
                    # rather than the synoptic map.
                    ft.Route(index=True, component=render_points),
                    ft.Route(path="map", component=render_map),
                    ft.Route(path="radar", component=render_radar),
                    ft.Route(path="obs", component=render_observations),
                ],
            ),
        ],
    )


@ft.component
def AppShell(settings, fetch: FetchController, usage_notice: bool = False):
    """Parent-route layout: outlet body + bottom panel + nav.

    Renders the matched child route into the central area. Reads
    ``use_route_location()`` to keep the NavigationBar highlight in
    sync with the URL, so a deep-link or back-button navigation
    correctly updates the tab indicator.
    """
    outlet = ft.use_route_outlet()
    location = ft.use_route_location()

    session = fetch.session
    fetch_running = session.running
    fetch_progress = session.progress
    fetch_status_text = session.status_text
    fetch_items = session.items
    stop_fetch = fetch.stop

    # ──────────────────────────────────────────────────────────
    # Bottom bar above the NavigationBar.
    #
    # 「このアプリについて」 is always there. 取得状況 (GPV download
    # status, per-frame log) and its chevron appear once there is a
    # fetch to show. Progress + Stop sit in the bar so they're
    # reachable even when the panel is collapsed OR when the user is
    # on a different tab.
    # ──────────────────────────────────────────────────────────
    bottom_panel_open, set_bottom_panel_open = ft.use_state(False)

    # Auto-open the panel the moment a background download starts, so the
    # user sees what's happening without having to hunt for it.
    def _autoopen_on_fetch_start():
        if fetch_running:
            set_bottom_panel_open(True)
    ft.use_effect(_autoopen_on_fetch_start, [fetch_running])

    done = fetch_progress.get("done", 0)
    total = fetch_progress.get("total", 0)

    has_fetch_items = bool(fetch_items)
    panel_open = bottom_panel_open and has_fetch_items

    fetch_tab_label = (
        f"取得状況 ({done}/{total})"
        if fetch_running else "取得状況"
    )

    bottom_panel_header = ft.Container(
        height=32,
        bgcolor=ft.Colors.SURFACE_CONTAINER,
        padding=ft.Padding.symmetric(horizontal=8, vertical=2),
        content=ft.Row(
            controls=[
                ft.TextButton(
                    fetch_tab_label,
                    visible=has_fetch_items,
                    on_click=lambda _: set_bottom_panel_open(True),
                ),
                ft.Container(expand=True),
                ft.Row(
                    spacing=4,
                    controls=[
                        AboutButton(settings=settings),
                        # Stop visible in the header whenever a fetch
                        # is running, regardless of which tab is open
                        # or whether the body is expanded.
                        ft.IconButton(
                            icon=ft.Icons.STOP_CIRCLE,
                            icon_size=18,
                            tooltip="取得を停止",
                            visible=fetch_running,
                            on_click=lambda _: stop_fetch(),
                        ),
                        ft.IconButton(
                            icon=(
                                ft.Icons.KEYBOARD_ARROW_DOWN
                                if panel_open
                                else ft.Icons.KEYBOARD_ARROW_UP
                            ),
                            icon_size=18,
                            visible=has_fetch_items,
                            tooltip=(
                                "下部パネルを閉じる"
                                if panel_open
                                else "下部パネルを開く"
                            ),
                            on_click=lambda _: set_bottom_panel_open(
                                not bottom_panel_open,
                            ),
                        ),
                    ],
                ),
            ],
        ),
    )

    # ── Tab body: 取得状況 (pip install-style detailed view) ──
    def _format_size(b):
        if b is None:
            return "—"
        if b < 1024:
            return f"{b} B"
        if b < 1024 * 1024:
            return f"{b / 1024:.0f} KB"
        return f"{b / (1024 * 1024):.1f} MB"

    def _format_duration(s):
        if s is None:
            return "—"
        if s < 1:
            return f"{int(s * 1000)} ms"
        if s < 60:
            return f"{s:.1f} s"
        return f"{int(s // 60)}m{int(s % 60):02d}s"

    _STATUS_GLYPH = {
        "pending": ("·", ft.Colors.OUTLINE),
        "checking": ("…", ft.Colors.AMBER),
        "downloading": ("↓", ft.Colors.PRIMARY),
        "done": ("✓", ft.Colors.GREEN),
        "cached": ("◎", ft.Colors.GREEN_300),
        "failed": ("✗", ft.Colors.RED),
        "cancelled": ("−", ft.Colors.OUTLINE),
    }

    _STATUS_LABEL_JA = {
        "pending": "待機中",
        "checking": "確認中",
        "downloading": "取得中",
        "done": "完了",
        "cached": "キャッシュ済",
        "failed": "失敗",
        "cancelled": "中止",
    }

    items = fetch_items
    n_done = sum(1 for it in items if it["status"] in ("done", "cached"))
    n_failed = sum(1 for it in items if it["status"] == "failed")
    n_total = len(items)
    total_bytes = sum(
        (it["size_bytes"] or 0) for it in items
        if it["status"] in ("done", "cached")
    )
    real_durations = [
        it["duration_s"] for it in items
        if it["status"] == "done" and it.get("duration_s")
    ]
    pending_count = sum(
        1 for it in items
        if it["status"] in ("pending", "checking", "downloading")
    )
    if real_durations and pending_count > 0:
        avg_s = sum(real_durations) / len(real_durations)
        eta_str = _format_duration(avg_s * pending_count)
    else:
        eta_str = "—"

    def _item_row(it):
        # "downloading (sfc/pl)" carries its kinds after the state word.
        state_word, _, detail = it["status"].partition(" ")
        glyph, color = _STATUS_GLYPH.get(state_word, ("?", ft.Colors.GREY))
        status_text = _STATUS_LABEL_JA.get(state_word, state_word)
        if detail:
            status_text = f"{status_text} {detail}"
        return ft.Row(
            spacing=8,
            controls=[
                ft.Text(glyph, color=color, size=12, width=14),
                ft.Text(
                    f"T+{it['step']}h", size=11, width=72,
                    font_family="monospace",
                ),
                ft.Text(
                    (
                        it["param"]
                        + (f"  [ext]" if it.get("stitched") else "")
                    ),
                    size=10, color=ft.Colors.GREY, width=110,
                    font_family="monospace",
                ),
                ft.Text(
                    _format_size(it.get("size_bytes")), size=10, width=72,
                    color=ft.Colors.GREY,
                ),
                ft.Text(
                    _format_duration(it.get("duration_s")), size=10, width=70,
                    color=ft.Colors.GREY,
                ),
                ft.Text(
                    status_text, size=10, color=color, expand=True,
                ),
            ],
        )

    fetch_tab_body = ft.Container(
        padding=ft.Padding.all(12),
        content=ft.Column(
            spacing=6,
            expand=True,
            controls=[
                ft.Row(
                    spacing=12,
                    controls=[
                        ft.Text(
                            (
                                "GPV 取得中" if fetch_running
                                else f"取得完了 ({n_done}/{n_total})"
                            ),
                            size=13, weight=ft.FontWeight.BOLD,
                        ),
                        ft.Text(
                            f"{n_done}/{n_total} フレーム",
                            size=11, color=ft.Colors.GREY,
                        ),
                        ft.Text(
                            f"DL 累計: {_format_size(total_bytes)}",
                            size=11, color=ft.Colors.GREY,
                        ),
                        ft.Text(
                            f"残り推定: {eta_str}",
                            size=11, color=ft.Colors.GREY,
                            visible=(pending_count > 0),
                        ),
                        ft.Text(
                            f"失敗: {n_failed}",
                            size=11, color=ft.Colors.RED,
                            visible=(n_failed > 0),
                        ),
                    ],
                ),
                ft.ProgressBar(
                    value=(n_done / n_total) if n_total else 0,
                    color=ft.Colors.PRIMARY,
                    visible=(n_total > 0),
                ),
                ft.Text(
                    fetch_status_text or "—",
                    size=10, color=ft.Colors.GREY,
                    visible=bool(fetch_status_text),
                ),
                ft.Divider(height=4),
                ft.ListView(
                    expand=True,
                    spacing=1,
                    controls=[_item_row(it) for it in items],
                ),
            ],
        ),
    )

    bottom_panel = ft.Column(
        spacing=0,
        controls=[
            bottom_panel_header,
            ft.Container(
                visible=panel_open,
                height=280,
                bgcolor=ft.Colors.SURFACE_CONTAINER_LOW,
                content=fetch_tab_body,
            ),
        ],
    )

    # NavigationBar mirrors the current route. Clicking a destination
    # calls page.navigate(...) instead of mutating component state, so
    # browser back/forward and deep links Just Work.
    selected_idx = next(
        (i for i, p in enumerate(_NAV_PATHS) if location == p),
        0,
    )
    nav = ft.NavigationBar(
        selected_index=selected_idx,
        on_change=lambda e: ft.context.page.navigate(
            _NAV_PATHS[e.control.selected_index],
        ),
        # Destination order matches _NAV_PATHS — 地点 first because it's
        # the default landing page; モデル, ナウキャスト and 観測 follow.
        destinations=[
            ft.NavigationBarDestination(
                icon=ft.Icons.LOCATION_ON, label="地点",
            ),
            ft.NavigationBarDestination(
                icon=ft.Icons.PUBLIC, label="モデル",
            ),
            ft.NavigationBarDestination(
                icon=ft.Icons.RADAR, label="ナウキャスト",
            ),
            ft.NavigationBarDestination(
                icon=ft.Icons.THERMOSTAT, label="観測",
            ),
        ],
    )

    return ft.SafeArea(
        expand=True,
        content=ft.Column(
            expand=True,
            spacing=0,
            controls=[
                UsageNotice() if usage_notice else ft.Container(),
                ft.Container(content=outlet, expand=True),
                bottom_panel,
                nav,
            ],
        ),
    )


@ft.component
def ConfigStatusPanel(result: LoadResult):
    # 設定の画面は作らない（first-run-setup）。場所と書き換え方を伝え、OS の編集ソフトで
    # 開くボタンだけを置く。Windows の人に AppData の奥のファイルを探させないため
    if result.status == "created":
        title = "設定ファイルを作りました"
        title_color = ft.Colors.AMBER
        lines = [
            "どこからデータを取るかは、この設定ファイルで選びます。アプリが勝手に決めることはありません。",
            "ファイルを開き、forecast_source（数値予報）・historical_source（気候値）・"
            "point_source（地点予報）を書き換えて保存し、アプリを起動し直してください。"
            "選べる値は、ファイルの中の説明にあります。",
            '気象庁のレーダー（ナウキャスト）とアメダスは、すべて "none" のままでも使えます。',
            "起動した日に 1 回、アプリの版と OS だけを作者の解析へ送ります（使われている台数を知るためです）。"
            "止めるには、設定ファイルの usage_report を false にしてください。",
        ]
    else:  # "invalid"
        title = "設定ファイルに誤りがあります"
        title_color = ft.Colors.RED
        lines = [
            f"理由: {result.error}",
            "直して保存し、アプリを起動し直してください。",
        ]

    return ft.Container(
        padding=24,
        content=ft.Column(
            spacing=12,
            controls=[
                ft.Text(title, size=22, weight=ft.FontWeight.BOLD, color=title_color),
                ft.Text(str(result.path), size=13, selectable=True, font_family="monospace"),
                OpenFileButton(result.path),
                *[ft.Text(line, size=13) for line in lines],
            ],
        ),
    )
