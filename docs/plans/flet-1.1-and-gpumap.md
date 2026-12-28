# Flet 1.2.2 への移行と、動く地図の部品を flet-gpumap へ切り替える（設計）

## 2026-12-28 の見直し（先に読む）

目標の版を **1.2.2** に替えた（12-24 に 1.2.0、12-27 に 1.2.2）。main の写しを別の環境で動かして確かめたこと:

- 試験は、Flet 1.2.2 と flet-gpumap 0.1.0 の環境で 139 件が通り、1 件は飛ばした。
  GRIB の 2 件は ecCodes の場所を渡せば通る（`ECCODES_DIR`）。
- **試験では見つからない、直す所が 2 つある。** 1.2 では `SegmentedButton.selected` が `set` で返り、番号で読むと落ちる。
  「図 / 動く地図」の切り替えが動かなくなる。
  - `components/radar_view.py` の `on_mode(e.control.selected[0])`
  - `components/map_view.py` の `set_view_mode(e.control.selected[0])`
  - `next(iter(e.control.selected))` にする（list でも set でも動く）。同じ形を見つける試験も足す。
- 1.2.0 で、拡張の Dart から書き戻す Python の項目には印が要るようになった。
  flet-gpumap と flet-gpufield の Dart には、書き戻しの呼び出しが見つからない。
- flet-gpumap は、Flet 1.2.0 で「flet-tools管理」が確かめ済み（flet-tools の README と CLAUDE.md）。
- 1.2.1 で、部品が描き直しの途中で例外を出すと画面が黙って固まる不具合が直った。この移行で、その直しも入る。
- まだ見ていない: 画面、動く地図（Impeller）、Windows の組み立て。


2026-11-08。設計: Opus（Weather アプリ開発）、実装: Sonnet（Weather アプリ実装）。

## 経緯

- 利用者より: 「fletの1.1が公開されています。このアプリでも、バージョンアップをしてもいい時期なのでは？」
- 利用者より: 「先に、flet-gpumap を公開するようにしますね」
- flet-gpumap 0.1.0 が PyPI に出た（2026-11-08、wheel と sdist、`requires_dist = flet>=1.0.4`）。
  - 「flet-tools管理」の報告:
    - Flutter 3.44（Flet 1.0.4）と 3.47.9（Flet 1.1.2）の両方で `flutter analyze` が通った。
    - Flet 1.1.0 の `flet build linux` で作った試しのアプリで、地図が出た。
    - weather の実データでは、まだ試していない。
- 2 つを 1 つの作業にする。動く地図を確かめる手間を 1 回にするため。

実装の前に読む skill: aiseed-conventions、flet-declarative、flet-component-basics。
`docs/gpu-map.md` と、ブランチ `prep/flet-gpumap`（8088543）の差分も読む。

## 1. 下準備: prep/flet-gpumap を今の main に載せ直す

- `prep/flet-gpumap` は main より 19 コミット遅れている。今の main を元に、作業用のブランチを新しく作る。
- prep の変更を、そのブランチの上へ写す。29 ファイル、+36/−1785 行。
  - 内容は次のとおり。
    - `packages/flet-gpufield` を消す。
    - environment.yml と client/pyproject.toml を `flet-gpumap==0.1.0` にする。
    - dev_packages をやめる。
    - 文書・skill・文言の名前を替える。
- ぶつかりうる所: READY_TIMEOUT の直し（295290c）、docs/gpu-map.md、OS に合わせた案内（CLIENT_HOWTO）、Windows のワークフローの paths（`packages/flet-gpufield/**`）。今の main の内容を残す方向で合わせる。
- 作業ツリーには、サイト（WeatherStatic/）の未コミットの作業（設計 I）がある。
  - 触らない。
  - ブランチの切り替えで、この作業を失わないようにする。`git stash` は使わず、別の作業ツリー（`git worktree`）で作業する。

## 2. Flet を 1.2.2 にする

次の場所の版を `1.2.2` にそろえる。
- `environment.yml`: `flet[all]>=0.85` を `flet[all]==1.2.2` に固定する。
  - 配布版と手元で、版がずれないようにするため。
- `client/pyproject.toml`: `flet==1.2.2`、`flet-gpumap==0.1.0`。
- `.github/workflows/windows-app.yml`: `flet==1.2.2`、`flet-cli==1.2.2`。
  - paths から `packages/flet-gpufield/**` を外す（prep で済んでいれば確かめるだけ）。
- `desktop/pyproject.toml` の依存の並びに、`flet-gpumap==0.1.0` を足す。flet の版も書いてあれば、そろえる。
- 手元の `.venv` を上げる（`mamba env update --prefix ./.venv -f environment.yml` か pip）。
  - 上げた結果のパッケージの版を、報告に書く。

### 1.1 で変わった所への手当て

1. **画面の地の色**: 既定が灰色系（明るい所は白、暗い所は #121212）になった。
   - いったん新しい色のままで画面を撮って、利用者に見せる。前の色味に戻すかは、利用者が決める。
     - 戻すなら `ft.Theme(surfaces=ft.ThemeSurfaces.TONAL)` を、`theme` と `dark_theme` の両方に入れる。
   - 決まるまでは、新しい色のままにする。
2. **Impeller（デスクトップの標準の描き方）**: 動く地図はシェーダーで描くので、いちばん気を付ける所。
   - Linux の実データで、色、格子の位置、海岸線との重なり、風の粒子、拡大・移動の速さを見る。
   - 前と見比べるため、1.0.4 のときの画面も撮っておく（main で先に撮る）。
   - 問題が出たら、まず `FLET_NO_IMPELLER` で Skia にして、原因が Impeller かどうかを切り分ける。
   - 直せなければ、配布版を Skia で組む（`impeller = false`）。そうするかは、私に知らせてから決める。
3. **`page.run_task` の戻り値**: handler の値を返すようになった。今のコードが戻り値を別の意味で使っていないか、grep で確かめる。
4. **Windows の組み立て**: 会社名・製品名を、flet build が自分で逃がすようになった。
   - desktop/pyproject.toml などで、手で `"` や `\` を逃がしている所があれば外す。
   - 仮の著作権の表示を書かなくなったので、要るなら `[tool.flet]` の copyright を入れる。
     入れるかは利用者に聞く（今は書かない）。
5. **アイコンとスプラッシュ**: flet build が、いつも作るようになった。配布版の exe のアイコンが変わっていないか見る。

## 3. 確かめ方

1. `PYTHONPATH=src ./.venv/bin/python -m pytest -q tests`。特に `test_flet_api_names`。
   1.1 で消えた・名前が変わった Flet の名前があれば、これで落ちる。
2. 手元（Linux のデスクトップ）で起動し、次の画面を開いて見る。
   - 地点予報（概要、変数のグラフ）
   - 天気図
   - ナウキャスト
   - 観測
   - 「このアプリについて」
3. 動く地図: `tools/build_client.sh` で組み、天気図とナウキャストの両方で実データを表示する。
   見る点は上の 2-2。
4. GitHub Actions: 作業ブランチを push して手動で流すか、利用者の指示で main に入れたときに、
   Windows 版の組み立てが通ること。
   - タグは、利用者が打つ。0.2.0 を提案する（動く地図の部品と Flet の版が変わるため）。
5. 報告に入れるもの: 画面の比べ（1.0.4 と 1.2.2、地の色と動く地図）、上げたパッケージの版、
   手当てした所、確かめていない所。

## 4. 終わったあと

- 「flet-tools管理」に、weather の main を flet-gpumap に切り替えたことを知らせる。
  先方の README の AIseed Weather の節を直してもらうため。知らせるのは Opus が行う。
- `docs/windows-app.md` と recipes の FLET_VERSION の話を、1.2.2 に合わせる。
- コミットと push は、利用者がそのセッションで指示したときだけ。
