/*
 * 小さな .xlsx の書き出し（zip と XML）。外の部品は使わない。
 *
 *   XlsxWrite.build([{ name, rows, widths, bold, freeze: [行, 列], filter }]) → Promise<Blob>
 *
 * rows は行の配列。セルは 数（数値として入る。0.0 の形で見せたいときは {n: 値}）、文字列（文字として
 * 入る。式にはならない）、null か ""（空欄）。bold が true なら 1 行目を太字にする。
 * 圧縮は CompressionStream があれば使い、無ければ圧縮せずに入れる（どちらも Excel で開ける）。
 */
(function (root) {
    "use strict";
    var MAX_ROWS = 1048576, CHUNK = 2000;
    var TABLE = (function () {
        var t = new Uint32Array(256);
        for (var n = 0; n < 256; n++) { var c = n; for (var k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; t[n] = c >>> 0; }
        return t;
    })();
    function crc(c, bytes) { for (var i = 0; i < bytes.length; i++) c = TABLE[(c ^ bytes[i]) & 255] ^ (c >>> 8); return c; }
    function esc(s) {
        // XML に書けない制御文字は落とす
        return String(s).replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ufffe\uffff]/g, "")
            .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
    }
    function col(i) { var s = ""; for (i++; i; i = Math.floor((i - 1) / 26)) s = String.fromCharCode(65 + (i - 1) % 26) + s; return s; }

    function sheetXml(s) {
        if (s.rows.length > MAX_ROWS) throw new Error("行が多すぎて Excel に入りません（" + s.rows.length.toLocaleString() + " 行）。期間か地点を減らしてください");
        var out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'];
        var fr = s.freeze && s.freeze[0] || 0, fc = s.freeze && s.freeze[1] || 0;
        if (fr || fc) {
            out.push('<sheetViews><sheetView workbookViewId="0"><pane' + (fc ? ' xSplit="' + fc + '"' : "") + (fr ? ' ySplit="' + fr + '"' : "") +
                ' topLeftCell="' + col(fc) + (fr + 1) + '" activePane="' + (fr && fc ? "bottomRight" : fr ? "bottomLeft" : "topRight") + '" state="frozen"/></sheetView></sheetViews>');
        }
        if (s.widths) out.push("<cols>" + s.widths.map(function (w, i) { return '<col min="' + (i + 1) + '" max="' + (i + 1) + '" width="' + w + '" customWidth="1"/>'; }).join("") + "</cols>");
        out.push("<sheetData>");
        var buf = "", wide = 0;
        s.rows.forEach(function (row, r) {
            var x = '<row r="' + (r + 1) + '">';
            if (row.length > wide) wide = row.length;
            for (var i = 0; i < row.length; i++) {
                var v = row[i], ref = col(i) + (r + 1), head = s.bold && r === 0 ? ' s="1"' : "";
                if (v === null || v === undefined || v === "") continue;
                if (typeof v === "number") x += '<c r="' + ref + '"><v>' + v + "</v></c>";
                else if (typeof v === "object") x += '<c r="' + ref + '" s="2"><v>' + v.n + "</v></c>";
                else x += '<c r="' + ref + '"' + head + ' t="inlineStr"><is><t xml:space="preserve">' + esc(v) + "</t></is></c>";
            }
            buf += x + "</row>";
            if (r % CHUNK === CHUNK - 1) { out.push(buf); buf = ""; }
        });
        out.push(buf, "</sheetData>");
        if (s.filter && s.rows.length > 1) out.push('<autoFilter ref="A1:' + col(wide - 1) + s.rows.length + '"/>');
        out.push("</worksheet>");
        return out;
    }

    function parts(sheets) {
        var H = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n', R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
            CT = "application/vnd.openxmlformats-officedocument.spreadsheetml.";
        var files = [
            ["[Content_Types].xml", [H + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="' + CT + 'sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="' + CT + 'styles+xml"/>' +
                sheets.map(function (s, i) { return '<Override PartName="/xl/worksheets/sheet' + (i + 1) + '.xml" ContentType="' + CT + 'worksheet+xml"/>'; }).join("") + "</Types>"]],
            ["_rels/.rels", [H + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="' + R + '/officeDocument" Target="xl/workbook.xml"/></Relationships>']],
            ["xl/workbook.xml", [H + '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="' + R + '"><sheets>' +
                sheets.map(function (s, i) { return '<sheet name="' + esc(s.name) + '" sheetId="' + (i + 1) + '" r:id="rId' + (i + 1) + '"/>'; }).join("") + "</sheets></workbook>"]],
            ["xl/_rels/workbook.xml.rels", [H + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' +
                sheets.map(function (s, i) { return '<Relationship Id="rId' + (i + 1) + '" Type="' + R + '/worksheet" Target="worksheets/sheet' + (i + 1) + '.xml"/>'; }).join("") +
                '<Relationship Id="rId' + (sheets.length + 1) + '" Type="' + R + '/styles" Target="styles.xml"/></Relationships>']],
            // 書式: 0 = 標準、1 = 太字の見出し、2 = 小数 1 桁
            ["xl/styles.xml", [H + '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><numFmts count="1"><numFmt numFmtId="164" formatCode="0.0"/></numFmts><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="3"><xf xfId="0"/><xf xfId="0" fontId="1" applyFont="1"/><xf xfId="0" numFmtId="164" applyNumberFormat="1"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>']]
        ];
        sheets.forEach(function (s, i) { files.push(["xl/worksheets/sheet" + (i + 1) + ".xml", sheetXml(s)]); });
        return files;
    }

    function u16(a, v) { a.push(v & 255, v >>> 8 & 255); }
    function u32(a, v) { u16(a, v & 0xffff); u16(a, v >>> 16); }

    function build(sheets) {
        var files;
        try { files = parts(sheets); } catch (e) { return Promise.reject(e); }
        var deflate = typeof CompressionStream === "function";
        try { if (deflate) new CompressionStream("deflate-raw"); } catch (e) { deflate = false; }
        var enc = new TextEncoder();
        return Promise.all(files.map(function (f) {
            var c = 0xffffffff, size = 0, chunks = f[1].map(function (t) { var b = enc.encode(t); c = crc(c, b); size += b.length; return b; });
            var raw = new Blob(chunks);
            var body = deflate ? new Response(raw.stream().pipeThrough(new CompressionStream("deflate-raw"))).blob() : Promise.resolve(raw);
            return body.then(function (b) { return { name: enc.encode(f[0]), body: b, size: size, crc: (c ^ 0xffffffff) >>> 0 }; });
        })).then(function (entries) {
            var out = [], central = [], at = 0;
            entries.forEach(function (e) {
                var common = [];                 // 版・フラグ（UTF-8）・方式・日時（1980-01-01 に固定）・CRC・大きさ
                u16(common, 20); u16(common, 0x800); u16(common, deflate ? 8 : 0); u16(common, 0); u16(common, 33);
                u32(common, e.crc); u32(common, e.body.size); u32(common, e.size); u16(common, e.name.length); u16(common, 0);
                var local = []; u32(local, 0x04034b50);
                out.push(new Uint8Array(local.concat(common)), e.name, e.body);
                var c = []; u32(c, 0x02014b50); u16(c, 20); c = c.concat(common); u16(c, 0); u16(c, 0); u16(c, 0); u32(c, 0); u32(c, at);
                central.push(new Uint8Array(c), e.name);
                at += 30 + e.name.length + e.body.size;
            });
            var len = central.reduce(function (n, x) { return n + x.length; }, 0), end = [];
            u32(end, 0x06054b50); u16(end, 0); u16(end, 0); u16(end, entries.length); u16(end, entries.length); u32(end, len); u32(end, at); u16(end, 0);
            return new Blob(out.concat(central, [new Uint8Array(end)]), { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" });
        });
    }

    root.XlsxWrite = { build: build, MAX_ROWS: MAX_ROWS };
    if (typeof module === "object" && module.exports) module.exports = root.XlsxWrite;
})(typeof window === "object" ? window : globalThis);
