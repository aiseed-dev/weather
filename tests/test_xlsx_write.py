# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""/data/custom/ の Excel の保存（assets/js/xlsx-write.js）。node か openpyxl が無ければ飛ばす。"""

import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

openpyxl = pytest.importorskip("openpyxl")
NODE = shutil.which("node")
JS = Path(__file__).resolve().parents[1] / "WeatherStatic" / "assets" / "js" / "xlsx-write.js"


@pytest.mark.skipif(not NODE, reason="node が無い")
@pytest.mark.parametrize("deflate", [True, False])
def test_browser_writer_makes_a_book_openpyxl_can_read(tmp_path, deflate):
    out = tmp_path / "a.xlsx"
    script = tmp_path / "t.js"
    script.write_text(("" if deflate else "globalThis.CompressionStream = undefined;\n") + r"""
const X = require(process.argv[2]);
const rows = [["年", "地点", "最高気温(℃)", "風向"], [1880, '=1+1 <&"東京', {n: 0}, "北"], [2024, "歌, 登", -0.5, null]];
for (let i = 0; i < 5000; i++) rows.push([2025, "x", i]);
X.build([{name: "説明", rows: [["空欄は 0 ではありません"]], widths: [100]},
         {name: "データ", rows, bold: true, filter: true, freeze: [1, 2], widths: [7, 14]}])
  .then(b => b.arrayBuffer()).then(a => require("fs").writeFileSync(process.argv[3], Buffer.from(a)));
""", "utf-8")
    subprocess.run([NODE, str(script), str(JS), str(out)], check=True, timeout=60)
    assert zipfile.ZipFile(out).testzip() is None
    wb = openpyxl.load_workbook(out)
    assert wb.sheetnames == ["説明", "データ"]
    ws = wb["データ"]
    assert [c.value for c in ws[2]] == [1880, '=1+1 <&"東京', 0, "北"]
    assert ws["B2"].data_type == "s" and ws["C2"].data_type == "n" and ws["C2"].number_format == "0.0"
    assert [c.value for c in ws[3]] == [2024, "歌, 登", -0.5, None]
    assert ws.max_row == 5003 and ws["C5003"].value == 4999
    assert ws.freeze_panes == "C2" and ws["A1"].font.bold and ws.auto_filter.ref == "A1:D5003"
