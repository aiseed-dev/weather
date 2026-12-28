/*
 * 気象データのダウンロードの「条件を指定して作る」（/data/custom/）。
 *
 * 地点・期間・項目を選ぶと、その場で表とグラフを出し、Excel（.xlsx。assets/js/xlsx-write.js）を作って保存する。
 * サーバーの処理は無い。読むのは配布しているファイルだけ:
 *   /data/daily/stations.json            地点の一覧
 *   /data/daily/stations/{code}.csv.gz   1 地点 × 全期間（最大 0.5MB ほど）
 *   {時別の置き場}/index.json             時別の値がある地点と年（無ければ「1時間ごと」を出さない）
 *   {時別の置き場}/{code}/{yyyy}.csv.gz   1 地点 × 1 年
 * 一度読んだファイルは持っておくので、期間や項目を変えても読み直さない。
 *
 * 選んだ内容は URL に入れる（?station=47895,47893&from=1994-07-01&to=1994-08-31&items=tmax,tmin）。
 * 値は配布の CSV のまま使い、ここで作るのは 1 か月ごとのまとめだけ。
 */
(function () {
    "use strict";
    var BASE = "/data/daily/", DAY = 86400000, MAX_ST = 20, ROWS = 200, MAX_FILES = 300;
    var HBASE = document.getElementById("dl").dataset.hourly;      // 時別の置き場（R2 は別のドメイン）
    var EL = [
        { id: "tmax", ja: "最高気温(℃)", q: "tmax_q", g: "t", m: "mean" },
        { id: "tmin", ja: "最低気温(℃)", q: "tmin_q", g: "t", m: "mean" },
        { id: "tavg", ja: "平均気温(℃)", q: "tavg_q", g: "t", m: "mean" },
        { id: "precip", ja: "降水量(mm)", q: "precip_q", g: "p", m: "sum" },
        { id: "sun", ja: "日照時間(時間)", q: null, g: "s", m: "sum" }
    ];
    // 時別。風向は文字のまま運ぶ
    var ELH = [
        { id: "temp", ja: "気温(℃)", q: "temp_q", g: "t" },
        { id: "precip", ja: "降水量(mm)", q: "precip_q", g: "p", m: "sum" },
        { id: "sun", ja: "日照時間(時間)", q: "sun_q", g: "s", m: "sum" },
        { id: "wind_speed", ja: "風速(m/s)", q: "wind_speed_q", g: "w" },
        { id: "wind_dir", ja: "風向", q: "wind_dir_q", g: "w", text: true },
        { id: "humidity", ja: "湿度(%)", q: "humidity_q", g: "h" },
        { id: "pressure", ja: "現地気圧(hPa)", q: "pressure_q", g: "h" }
    ];
    var $ = function (id) { return document.getElementById(id); };
    var list = [], byCode = {}, cache = {}, hindex = null, S, view = null, busy = 0;
    function E() { return S.unit === "hour" ? ELH : EL; }

    /* ---------- 日付。時差に触れないよう、1970-01-01 からの日数（UTC）で持つ ---------- */
    function toDay(s) {
        var m = /^(\d{4})-(\d\d?)-(\d\d?)$/.exec(s || "");
        if (!m) return null;
        var t = Date.UTC(+m[1], m[2] - 1, +m[3]), d = new Date(t);
        return d.getUTCDate() === +m[3] ? t / DAY : null;
    }
    function toStr(d) { return new Date(d * DAY).toISOString().slice(0, 10); }
    function yearOf(d) { return new Date(d * DAY).getUTCFullYear(); }
    function jan1(y) { return Date.UTC(y, 0, 1) / DAY; }
    // 行の日時。時別は 1970-01-01 0 時からの時間数で持つ
    function stamp(d, ja) {
        if (S.unit === "month") return toStr(d).slice(0, 7);
        if (S.unit === "day") return toStr(d);
        return new Date(d * 3600000).toISOString().slice(0, 16).replace("T", ja ? " " : "T");
    }

    /* ---------- 読む ---------- */
    function text(res) {
        return res.arrayBuffer().then(function (buf) {
            var b = new Uint8Array(buf);
            // 途中の機器が展開して渡すことがあるので、名前ではなく中身の先頭で見分ける
            if (!(b[0] === 0x1f && b[1] === 0x8b)) return new TextDecoder().decode(b);
            if (!window.DecompressionStream) throw new Error("このブラウザでは圧縮ファイルを開けません。新しい版でお試しください");
            return new Response(new Blob([b]).stream().pipeThrough(new DecompressionStream("gzip"))).text();
        });
    }
    function parse(csv) {
        var lines = csv.split("\n"), head = lines[0].trim().split(","), n = lines.length - 1;
        while (n > 0 && !lines[n]) n--;
        var out = { n: n, day: new Int32Array(n), col: {} }, want = [];
        EL.forEach(function (e) {
            [e.id, e.q].forEach(function (c) {
                var i = c ? head.indexOf(c) : -1;
                if (i >= 0) want.push([i, out.col[c] = new Float32Array(n).fill(NaN)]);
            });
        });
        var di = head.indexOf("date");
        for (var r = 0; r < n; r++) {
            var f = lines[r + 1].split(",");
            out.day[r] = toDay(f[di]);
            for (var k = 0; k < want.length; k++) { var v = f[want[k][0]]; if (v !== "" && v !== undefined) want[k][1][r] = +v; }
        }
        // 年ごとに、値のある日の割合（帯の濃さ）
        out.have = {};
        EL.forEach(function (e) {
            var c = out.col[e.id], h = out.have[e.g] = out.have[e.g] || {};
            if (c) for (var i = 0; i < n; i++) if (c[i] === c[i]) { var y = yearOf(out.day[i]); (h[y] = h[y] || {})[e.id] = (h[y][e.id] || 0) + 1; }
        });
        return out;
    }
    // 時別の年のファイル。時刻は「その時刻まで」の値で、1 月 1 日 1 時から翌年 1 月 1 日 0 時まで
    function parseHours(csv) {
        var lines = csv.split("\n"), head = lines[0].trim().split(","), ti = head.indexOf("time"), out = { t: [], col: {} }, want = [];
        ELH.forEach(function (e) { [e.id, e.q].forEach(function (c) { var i = head.indexOf(c); if (i >= 0) want.push([i, out.col[c] = [], c === "wind_dir"]); }); });
        for (var r = 1; r < lines.length; r++) {
            if (!lines[r]) continue;
            var f = lines[r].trim().split(",");
            out.t.push(Date.parse(f[ti] + ":00Z") / 3600000);
            want.forEach(function (w) { var v = f[w[0]]; w[1].push(w[2] ? v || NaN : v === "" || v === undefined ? NaN : +v); });
        }
        return out;
    }
    function years(code) {
        var y = new Set(), h = hindex && hindex.stations[code] || {};
        Object.keys(h).forEach(function (e) { h[e].forEach(function (p) { for (var i = p[0]; i <= p[1]; i++) y.add(i); }); });
        return Array.from(y).sort();
    }
    function loadHours(code) {
        var a = yearOf(S.from), z = yearOf(S.to), ys = years(code).filter(function (y) { return y >= a && y <= z; });
        return Promise.all(ys.map(function (y) {
            var k = code + "/" + y;
            if (!cache[k]) {
                cache[k] = fetch(HBASE + k + ".csv.gz").then(function (r) { if (!r.ok) throw new Error(name(code) + "の" + y + "年の時別の値を読めませんでした（" + r.status + "）"); return text(r); }).then(parseHours);
                cache[k].catch(function () { delete cache[k]; });
            }
            return cache[k];
        })).then(function (parts) {
            var d = { n: 0, day: [], col: {}, have: {} }, h = hindex.stations[code] || {};
            parts.forEach(function (p) {
                ELH.forEach(function (e) { [e.id, e.q].forEach(function (c) { var o = d.col[c] = d.col[c] || []; for (var i = 0; i < p.t.length; i++) o.push(p.col[c] ? p.col[c][i] : NaN); }); });
                p.t.forEach(function (t) { d.day.push(t); });
            });
            d.n = d.day.length;
            ELH.forEach(function (e) { (h[e.id] || []).forEach(function (p) { var g = d.have[e.g] = d.have[e.g] || {}; for (var y = p[0]; y <= p[1]; y++) g[y] = { x: 365 }; }); });
            return d;
        });
    }
    function load(code) {
        if (S.unit === "hour") return loadHours(code);
        if (!cache[code]) {
            cache[code] = fetch(BASE + "stations/" + code + ".csv.gz").then(function (r) {
                if (!r.ok) throw new Error(name(code) + "のファイルを読めませんでした（" + r.status + "）");
                return text(r);
            }).then(parse);
            cache[code].catch(function () { delete cache[code]; });
        }
        return cache[code];
    }
    function name(code) { return (byCode[code] && byCode[code].name) || String(code); }

    /* ---------- 作る: 選んだ内容 → 表 ---------- */
    function pick(d, e, i) {
        var v = d.col[e.id] ? d.col[e.id][i] : NaN;
        if (S.strict && e.q && d.col[e.q] && d.col[e.q][i] <= 4) return NaN;
        return v;
    }
    function build(sets) {
        var els = E().filter(function (e) { return S.items.indexOf(e.id) >= 0; }), rows = [], blanked = 0, month = S.unit === "month",
            hour = S.unit === "hour", from = hour ? S.from * 24 + 1 : S.from, to = hour ? S.to * 24 + 24 : S.to;
        sets.forEach(function (d, s) {
            var code = S.station[s], i, j;
            for (i = 0; i < d.n && d.day[i] < from; i++);
            if (!month) {
                for (; i < d.n && d.day[i] <= to; i++) {
                    var any = false, v = els.map(function (e) {
                        var x = pick(d, e, i);
                        if (x !== x && d.col[e.id] && d.col[e.id][i] === d.col[e.id][i]) blanked++;
                        if (x === x) any = true;
                        return x;
                    });
                    if (any) rows.push({ d: d.day[i], s: s, v: v });
                }
                return;
            }
            while (i < d.n && d.day[i] <= S.to) {
                var t = new Date(d.day[i] * DAY), y = t.getUTCFullYear(), m = t.getUTCMonth(),
                    first = Date.UTC(y, m, 1) / DAY, end = Date.UTC(y, m + 1, 1) / DAY,
                    sum = els.map(function () { return 0; }), cnt = els.map(function () { return 0; });
                for (; i < d.n && d.day[i] < end && d.day[i] <= S.to; i++) for (j = 0; j < els.length; j++) {
                    var x = pick(d, els[j], i);
                    if (x === x) { sum[j] += Math.round(x * 10); cnt[j]++; } else if (d.col[els[j].id] && d.col[els[j].id][i] === d.col[els[j].id][i]) blanked++;
                }
                if (cnt.some(Boolean)) rows.push({
                    d: first, s: s, n: cnt, len: end - first,
                    v: sum.map(function (q, k) { return cnt[k] ? (els[k].m === "sum" ? q / 10 : Math.round(q / cnt[k]) / 10) : NaN; })
                });
            }
        });
        return { els: els, rows: rows, blanked: blanked, month: month, start: from, len: to - from + 1 };
    }
    function table(b, ja, wide) {
        var multi = S.station.length > 1, head, body, uses = b.month;
        function f(x) { return typeof x === "string" ? x : x === x ? (Math.round(x * 10) / 10).toFixed(1) : ""; }
        function title(e) { return ja ? (b.month ? e.ja.replace("(", (e.m === "sum" ? "の合計(" : "の月平均(")) : e.ja) : e.id; }
        function days(e) { return ja ? e.ja.replace(/\(.*/, "") + "の日数" : e.id + "_days"; }
        var date = { month: ["month", "年月"], day: ["date", "年月日"], hour: ["time", "日時"] }[S.unit][ja ? 1 : 0];
        if (wide && multi) {
            head = [date];
            S.station.forEach(function (c) { b.els.forEach(function (e) {
                head.push(ja ? name(c) + " " + title(e) : e.id + "_" + c);
                if (uses) head.push(ja ? name(c) + " " + days(e) : e.id + "_days_" + c);
            }); });
            var map = new Map(), w = b.els.length * (uses ? 2 : 1);
            b.rows.forEach(function (r) {
                var a = map.get(r.d);
                if (!a) map.set(r.d, a = new Array(1 + w * S.station.length).fill(""));
                r.v.forEach(function (x, k) { var p = 1 + r.s * w + k * (uses ? 2 : 1); a[p] = f(x); if (uses) a[p + 1] = String(r.n[k]); });
            });
            body = Array.from(map.keys()).sort(function (x, y) { return x - y; }).map(function (k) { var a = map.get(k); a[0] = stamp(k, ja); return a; });
        } else {
            head = [date].concat(ja ? ["地点番号", "地点"] : ["station_code", "station_name"]);
            b.els.forEach(function (e) { head.push(title(e)); if (uses) head.push(days(e)); });
            body = b.rows.map(function (r) {
                var a = [stamp(r.d, ja), String(S.station[r.s]), name(S.station[r.s])];
                r.v.forEach(function (x, k) { a.push(f(x)); if (uses) a.push(String(r.n[k])); });
                return a;
            });
        }
        return { head: head, body: body };
    }
    // 表（見出しと文字の行）を、Excel の行にする。日付は年・月・日の列に分ける（1900 年より前を Excel は日付にできない）。
    // 時別の「時」は 1〜24（24 時はその日の終わり）
    function dateCells(k) {
        if (S.unit === "month") { var m = new Date(k * DAY); return [m.getUTCFullYear(), m.getUTCMonth() + 1]; }
        var h = null, d = k;
        if (S.unit === "hour") { h = ((k % 24) + 24) % 24 || 24; d = Math.floor((k - 1) / 24); }
        var t = new Date(d * DAY), out = [t.getUTCFullYear(), t.getUTCMonth() + 1, t.getUTCDate()];
        return h === null ? out : out.concat(h);
    }
    function sheets(b, t) {
        var wide = S.wide && S.station.length > 1, lead = wide ? 1 : 3;
        var dates = { month: ["年", "月"], day: ["年", "月", "日"], hour: ["年", "月", "日", "時"] }[S.unit];
        var keys = wide ? Array.from(new Set(b.rows.map(function (r) { return r.d; }))).sort(function (x, y) { return x - y; })
            : b.rows.map(function (r) { return r.d; });
        var value = function (x) {
            if (x === "") return null;
            if (!/^-?\d+(\.\d+)?$/.test(x)) return x;
            return x.indexOf(".") >= 0 ? { n: Number(x) } : Number(x);
        };
        var head = dates.concat(t.head.slice(1));
        var rows = [head].concat(t.body.map(function (r, i) {
            var out = dateCells(keys[i]);
            if (!wide) out.push(Number(r[1]), r[2]);
            return out.concat(r.slice(lead).map(value));
        }));
        var about = ["気象庁の観測データ（" + ({ month: "1か月ごと", day: "1日ごと", hour: "1時間ごと" })[S.unit] + "）",
            "地点: " + S.station.map(function (c) { return name(c) + "（" + c + "）"; }).join("、"),
            "期間: " + toStr(S.from) + " から " + toStr(S.to) + " まで",
            "項目: " + b.els.map(function (e) { return e.ja; }).join("、"),
            "空欄は「観測していない」か「値がない」です。0 ではありません。",
            S.strict ? "観測の足りない値（気象庁の品質情報が 4 以下）は空欄にしています。"
                : "観測の足りない値（気象庁の品質情報が 4 以下）も入っています。平均や順位の計算では注意してください。"];
        if (S.unit === "month") about.push("月の値は、日の値から当サイトが計算しました。気温は平均、降水量と日照時間は合計です。「日数」は計算に使った日の数です。");
        if (S.unit === "hour") about.push("時刻は日本時間で、その時刻「まで」です。降水量と日照時間は前 1 時間の合計です。24 時はその日の終わりです。");
        about.push("出典: 気象庁ホームページ（https://www.jma.go.jp/）。当サイトが形式を変えて集めたもので、気象庁が作成したものではありません。",
            "利用条件: 公共データ利用規約（第1.0版）に準拠。使うときは出典と、加工したデータであることを書いてください。");
        var widths = head.map(function (h, i) { return i < dates.length ? (i ? 5 : 7) : Math.min(30, Math.max(9, Math.round(h.length * 1.8))); });
        return [{ name: "説明", rows: about.map(function (x) { return [x]; }), widths: [100] },
            { name: "データ", rows: rows, widths: widths, bold: true, filter: true, freeze: [1, dates.length + (wide ? 0 : 2)] }];
    }

    /* ---------- 画面 ---------- */
    function el(tag, attrs, kids) {
        var n = document.createElement(tag);
        Object.keys(attrs || {}).forEach(function (k) { if (k === "text") n.textContent = attrs[k]; else if (k === "on") n.addEventListener("click", attrs[k]); else n.setAttribute(k, attrs[k]); });
        (kids || []).forEach(function (c) { n.appendChild(c); });
        return n;
    }
    function css(v) { return getComputedStyle($("dl")).getPropertyValue(v).trim() || "#888"; }
    function canvas(c, h) {
        var w = c.parentNode.clientWidth, r = window.devicePixelRatio || 1;
        c.width = w * r; c.height = h * r; c.style.height = h + "px";
        var x = c.getContext("2d"); x.scale(r, r); x.font = "12px sans-serif"; return { x: x, w: w, h: h };
    }

    var axis = { a: 1960, b: new Date().getFullYear() + 1, w: 1, g: 0 };      // g: 地点の名前を書く左の余白
    function yx(d) { var y = yearOf(d); return axis.g + ((y + (d - jan1(y)) / 366) - axis.a) / (axis.b - axis.a) * (axis.w - axis.g); }
    function timeline(sets) {
        var rowH = 26, h = Math.max(1, sets.length) * rowH + 24, first = 9999;
        S.station.forEach(function (c) { first = Math.min(first, +byCode[c].first.slice(0, 4)); });
        axis.a = Math.min(1976, first);
        axis.b = new Date().getFullYear() + 1;
        var c = canvas($("dl-tlc"), h), x = c.x, G; axis.w = c.w;
        G = axis.g = sets.length > 1 ? Math.min(90, Math.max.apply(null, S.station.map(function (s) { return x.measureText(name(s)).width; })) + 10) : 0;
        var px = (c.w - G) / (axis.b - axis.a), muted = css("--muted"), track = css("--track");
        sets.forEach(function (d, s) {
            if (G) { x.globalAlpha = 1; x.fillStyle = css("--text"); x.fillText(name(S.station[s]), 0, s * rowH + 17, G - 6); }
            ["t", "p", "s"].forEach(function (g, k) {
                var y0 = s * rowH + 3 + k * 7;
                x.globalAlpha = 1; x.fillStyle = track; x.fillRect(G, y0, c.w - G, 6);
                x.fillStyle = css("--" + g);
                Object.keys(d.have[g] || {}).forEach(function (y) {
                    var best = Math.max.apply(null, Object.values(d.have[g][y])) / 365;
                    x.globalAlpha = 0.25 + 0.75 * Math.min(1, best);
                    x.fillRect(G + (y - axis.a) * px, y0, Math.max(1, px - (px > 5 ? 1 : 0)), 6);
                });
            });
        });
        x.globalAlpha = 1; x.fillStyle = muted; x.strokeStyle = muted;
        var step = (axis.b - axis.a) > 80 ? (c.w < 500 ? 40 : 20) : (c.w < 500 ? 20 : 10);
        for (var y = Math.ceil(axis.a / step) * step; y < axis.b; y += step) {
            var p = G + (y - axis.a) * px, t = String(y), tw = x.measureText(t).width;
            x.fillRect(p, h - 20, 1, 5); x.fillText(t, Math.min(Math.max(G, p - tw / 2), c.w - tw), h - 3);
        }
        windowBox();
    }
    function windowBox() {
        var w = $("dl-win"), a = Math.max(0, yx(S.from)), b = Math.min(axis.w, yx(S.to + 1));
        w.hidden = false; w.style.left = a + "px"; w.style.width = Math.max(6, b - a) + "px";
        w.querySelectorAll("b").forEach(function (h) {
            var y = yearOf(h.dataset.h === "from" ? S.from : S.to);
            h.setAttribute("aria-valuenow", y); h.setAttribute("aria-valuemin", axis.a); h.setAttribute("aria-valuemax", axis.b - 1);
        });
    }

    function chart(b) {
        var c = canvas($("dl-chart"), 220), x = c.x, L = 38, R = 50, T = 10, B = 22, W = c.w - L - R, H = c.h - T - B;
        var rows = b.rows.filter(function (r) { return r.s === 0; }), muted = css("--muted"), line = css("--border");
        x.fillStyle = muted;
        if (!rows.length) { x.fillText("この期間のデータはありません", L, 60); return; }
        // 1 画素に何日も入るときは、その中の最高と最低（降水は最大）で描く。平均すると極端な日が消える
        var ti = [], pi = -1; b.els.forEach(function (e, i) { if (e.g === "t") ti.push(i); if (e.id === "precip") pi = i; });
        var n = b.len, d0 = b.start, bins = Math.min(Math.floor(W), b.month ? rows.length : n), bw = W / bins, lo = [], hi = [], pr = [];
        rows.forEach(function (r, k) {
            var i = b.month ? k : Math.min(bins - 1, Math.floor((r.d - d0) / n * bins));
            ti.forEach(function (j) { var v = r.v[j]; if (v === v) { lo[i] = lo[i] === undefined ? v : Math.min(lo[i], v); hi[i] = hi[i] === undefined ? v : Math.max(hi[i], v); } });
            if (pi >= 0 && r.v[pi] === r.v[pi]) pr[i] = Math.max(pr[i] || 0, r.v[pi]);
        });
        var a = Infinity, z = -Infinity, pm = 10; lo.forEach(function (v) { a = Math.min(a, v); }); hi.forEach(function (v) { z = Math.max(z, v); }); pr.forEach(function (v) { pm = Math.max(pm, v); });
        var has = a < Infinity, st = 5;
        if (has) { while ((z - a) / st > 6) st *= 2; a = Math.floor(a / st) * st; z = Math.ceil(z / st) * st; if (a === z) z += st; }
        var ty = function (v) { return T + H - (v - a) / (z - a) * H; };
        if (has) for (var g = a; g <= z; g += st) { x.fillStyle = line; x.fillRect(L, Math.round(ty(g)), W, 1); x.fillStyle = muted; x.fillText(g + "°", 2, ty(g) + 4); }
        if (pi >= 0) {
            x.fillStyle = css("--p"); x.globalAlpha = 0.55; var ph = has ? H * 0.5 : H;
            pr.forEach(function (v, i) { var q = v / pm * ph; x.fillRect(L + i * bw, T + H - q, Math.max(1, bw - (bw > 4 ? 1 : 0)), q); });
            x.globalAlpha = 1; x.fillText(Math.round(pm) + " mm", c.w - R + 4, T + H - ph + 4);
        }
        if (has) {
            x.fillStyle = x.strokeStyle = css("--t");
            if (bw > 3 || ti.length === 1) {            // 1 本だけなら、日が詰まっていても線のほうが読める
                ti.forEach(function (j, k) {
                    x.globalAlpha = [1, 0.75, 0.5][k]; x.lineWidth = 1.8; x.beginPath(); var pen = false, prev = null;
                    rows.forEach(function (r, m) {
                        var v = r.v[j]; if (v !== v) { pen = false; return; }
                        var i = b.month ? m : (r.d - d0) / n * bins; if (!b.month && prev !== null && r.d - prev > 1) pen = false; prev = r.d;
                        x[pen ? "lineTo" : "moveTo"](L + (i + 0.5) * bw, ty(v)); pen = true;
                    });
                    x.stroke();
                });
            } else lo.forEach(function (v, i) { x.globalAlpha = 0.8; x.fillRect(L + i * bw, ty(hi[i]), Math.max(1, bw), Math.max(1.5, ty(v) - ty(hi[i]))); });
            x.globalAlpha = 1;
        }
        x.fillStyle = muted; var s0 = toStr(S.from), s1 = toStr(S.to);
        x.fillText(s0, L, c.h - 4); x.fillText(s1, c.w - R - x.measureText(s1).width, c.h - 4);
    }
    function stats(b) {
        var box = $("dl-stat"); box.textContent = "";
        var rows = b.rows.filter(function (r) { return r.s === 0; });
        if (S.station.length > 1) box.appendChild(el("span", { text: "グラフは" + name(S.station[0]) }));
        b.els.forEach(function (e, j) {
            if (e.text) return;
            var top = null, low = null, sum = 0;
            rows.forEach(function (r) { var v = r.v[j]; if (v === v) { sum += v; if (!top || v > top.v[j]) top = r; if (!low || v < low.v[j]) low = r; } });
            if (!top) return;
            var u = /\((.*)\)/.exec(e.ja)[1], r = e.id === "tmin" ? low : top;
            box.appendChild(el("span", { text: e.ja.replace(/\(.*/, "") + "の" + (e.id === "tmin" ? "いちばん低い" : "いちばん" + (e.m === "sum" ? "多い" : e.id === "wind_speed" ? "強い" : "高い")) + ({ month: "月", day: "日", hour: "時刻" })[S.unit] + ": " + r.v[j].toFixed(1) + u + "（" + stamp(r.d, true) + "）" + (e.m === "sum" ? "・合計 " + sum.toFixed(1) + u : "") }));
        });
    }
    function preview(t) {
        var box = $("dl-table"), words = S.wide && S.station.length > 1 ? 1 : 3; box.textContent = "";
        var cls = function (i) { return i < words ? { "class": "l" } : {}; };
        var tb = el("table", {}, [
            el("thead", {}, [el("tr", {}, t.head.map(function (h, i) { return el("th", Object.assign({ text: h, scope: "col" }, cls(i))); }))]),
            el("tbody", {}, t.body.slice(0, ROWS).map(function (r) { return el("tr", {}, r.map(function (v, i) { return el("td", Object.assign({ text: v }, cls(i))); })); }))
        ]);
        box.appendChild(tb);
        if (t.body.length > ROWS) box.appendChild(el("p", { "class": "dl-sub", style: "padding:6px 12px", text: "先頭の " + ROWS + " 行です。保存する Excel には " + t.body.length.toLocaleString() + " 行すべてが入ります。" }));
    }
    function code(title, body, wrap) {
        var b = el("button", { type: "button", "class": "dl-soft", text: "コピー" });
        b.addEventListener("click", function () {
            navigator.clipboard.writeText(body).then(function () { b.textContent = "コピーしました"; setTimeout(function () { b.textContent = "コピー"; }, 1800); track("copy"); });
        });
        return el("div", {}, [el("h3", {}, [el("span", { text: title }), b]), el("pre", wrap ? { "class": "wrap", text: body } : { text: body })]);
    }
    function snippets() {
        if (S.unit === "hour") return hourSnippets();
        var o = location.origin + BASE, codes = S.station, cols = S.items, a = toStr(S.from), z = toStr(S.to),
            names = codes.map(function (c) { return name(c); }).join("・");
        var urls = codes.map(function (c) { return o + "stations/" + c + ".nc"; });
        var py = "import urllib.request\nimport xarray as xr\n\n" +
            "# " + names + "（1 地点 = 1 ファイル、全期間の NetCDF）\n" +
            "for code in [" + codes.join(", ") + "]:\n" +
            "    url = f\"" + o + "stations/{code}.nc\"\n" +
            "    req = urllib.request.Request(url, headers={\"User-Agent\": \"my-analysis\"})\n" +
            "    with urllib.request.urlopen(req) as r, open(f\"{code}.nc\", \"wb\") as f:\n" +
            "        f.write(r.read())\n" +
            "    ds = xr.open_dataset(f\"{code}.nc\").isel(station=0).sel(time=slice(\"" + a + "\", \"" + z + "\"))\n" +
            "    print(ds[[" + cols.map(function (c) { return '"' + c + '"'; }).join(", ") + "]].to_dataframe())\n";
        var p2 = $("dl-p2"); p2.textContent = "";
        p2.appendChild(code("Python（xarray）", py)); p2.appendChild(code("ファイルの URL", urls.join("\n") + "\n"));
        var ask = "気象庁の観測データを使って、次のことを調べてください。\n\n【ここに知りたいことを書く。例: 猛暑日の日数は年ごとにどう変わったか】\n\n" +
            "対象: " + names + "、" + a + " から " + z + " まで\n" +
            "データ（NetCDF。1 ファイルに 1 地点の全期間。単位・欠測・出典はファイルの中にあります）:\n" + codes.map(function (c) { return "- " + name(c) + ": " + o + "stations/" + c + ".nc"; }).join("\n") + "\n\n" +
            "変数: tmax・tmin・tavg（最高・最低・平均気温 ℃）、precip（日降水量 mm）、sun（日照時間）、*_q（品質情報）。次元は station と time\n" +
            "注意:\n- 欠測は 0 として扱わないでください。\n- *_q が 4 以下の値は観測が足りないので、平均や順位に入れないでください。\n- 値の無い期間や項目があります。使った日数も書いてください。\n- Python で URL を読むときは、User-Agent を指定してください。ファイルは丸ごと取ってから開いてください。\n" +
            "- ファイルを開けないときは、" + codes.map(function (c) { return location.origin + "/data/station/" + c + ".json"; }).join(" と ") + " に平年値・直近の値・記録があります。\n" +
            "- 出典は「気象庁ホームページ（weather.time-j.net が加工したデータを使用）」と書いてください。\n";
        var p3 = $("dl-p3"); p3.textContent = "";
        p3.appendChild(el("p", { "class": "dl-note", text: "選んだ地点と期間が入った頼み方の文です。ファイルを読める AI（コードを実行できるもの）に貼ってください。URL を開けない AI には、上で保存した Excel を一緒に渡します。" }));
        p3.appendChild(code("AI への頼み方", ask, true));
    }
    function hourSnippets() {
        var a = yearOf(S.from), z = yearOf(S.to), abs = new URL(HBASE, location.href).href, files = [];
        S.station.forEach(function (c) { years(c).forEach(function (y) { if (y >= a && y <= z) files.push(abs + c + "/" + y + ".csv.gz"); }); });
        var names = S.station.map(name).join("・"), cols = S.items.map(function (c) { return '"' + c + '"'; }).join(", "), f = toStr(S.from), t = toStr(S.to);
        var ls = files.length > 12 ? files.slice(0, 12).concat("…（ほか " + (files.length - 12) + " 本。{地点番号}/{年}.csv.gz の形です）") : files;
        var py = "import pandas as pd\n\n# " + names + "（1 地点 × 1 年 = 1 ファイル）\nbase = \"" + abs + "{}/{}.csv.gz\"\nfiles = [(code, year)\n         for code in [" + S.station.join(", ") + "]\n         for year in range(" + a + ", " + z + " + 1)]\ndf = pd.concat(\n    pd.read_csv(base.format(code, year), parse_dates=[\"time\"],\n                storage_options={\"User-Agent\": \"my-analysis\"})\n    for code, year in files)\nprint(df[[\"time\", \"station_name\", " + cols + "]])\n";
        var p2 = $("dl-p2"), p3 = $("dl-p3"); p2.textContent = p3.textContent = "";
        p2.appendChild(code("Python（pandas）", py)); p2.appendChild(code("ファイルの URL", ls.join("\n") + "\n"));
        p3.appendChild(el("p", { "class": "dl-note", text: "選んだ地点と期間が入った頼み方の文です。ファイルを読める AI（コードを実行できるもの）に貼ってください。URL を開けない AI には、上で保存した Excel を一緒に渡します。" }));
        p3.appendChild(code("AI への頼み方", "気象庁の観測データ（1時間ごと）を使って、次のことを調べてください。\n\n【ここに知りたいことを書く。例: 夏の夜、気温が 25 ℃を下回るのは何時ごろか】\n\n対象: " + names + "、" + f + " から " + t + " まで\nデータ（gzip の CSV、UTF-8、1 行 = 1 時間）:\n" + ls.map(function (u) { return "- " + u; }).join("\n") +
            "\n\n列: time（日本時間）、station_code、station_name、temp（気温 ℃）、precip（降水量 mm）、sun（日照 時間）、wind_speed（風速 m/s）、wind_dir（風向）、humidity（湿度 %）、*_q（品質情報）\n注意:\n- time はその時刻「まで」です。気温・風・湿度はその時刻の値、降水量と日照は前 1 時間の合計です。\n- 空欄は欠測です。0 として扱わないでください。\n- *_q が 4 以下の値は観測が足りないので、統計に入れないでください。\n- 出典は「気象庁ホームページ（weather.time-j.net が加工したデータを使用）」と書いてください。\n", true));
    }
    function warn(sets) {
        var box = $("dl-warn"), out = []; box.textContent = "";
        sets.forEach(function (d, s) {
            var none = [], part = [];
            var hour = S.unit === "hour", a = view.b.start, len = hour ? view.b.len : S.to - S.from + 1, z = a + len - 1;
            E().forEach(function (e) {
                if (S.items.indexOf(e.id) < 0) return;
                var c = d.col[e.id], n = 0, first = null;
                if (c) for (var i = 0; i < d.n; i++) if (d.day[i] >= a && d.day[i] <= z && c[i] === c[i]) { n++; if (first === null) first = d.day[i]; }
                var label = e.ja.replace(/\(.*/, "");
                if (!n) none.push(label); else if (n < len * 0.8) part.push(label + "（" + (hour ? stamp(first, true) : toStr(first)) + " から、" + n.toLocaleString() + (hour ? "時間分）" : "日分）"));
            });
            if (none.length) out.push(name(S.station[s]) + "のこの期間には、" + none.join("・") + "のデータがありません。");
            if (part.length) out.push(name(S.station[s]) + "は、この期間の一部だけです: " + part.join("、"));
        });
        if (view && view.b.blanked) out.push("観測の足りない値を " + view.b.blanked.toLocaleString() + " 個、空欄にしました。");
        if (out.length) box.appendChild(el("div", { "class": "dl-warn" }, out.slice(0, 6).map(function (t) { return el("div", { text: t }); })));
    }

    function render() {
        var my = ++busy;
        chips(); fields(); url();
        if (!S.station.length) {
            view = null; $("dl-save").disabled = true; $("dl-sum").textContent = "地点を選んでください"; $("dl-warn").textContent = "";
            $("dl-table").textContent = $("dl-stat").textContent = ""; timeline([]); var c = canvas($("dl-chart"), 10); c.x.clearRect(0, 0, c.w, c.h); return;
        }
        if (S.unit === "hour") {
            var count = S.station.reduce(function (k, c) { return k + years(c).filter(function (y) { return y >= yearOf(S.from) && y <= yearOf(S.to); }).length; }, 0);
            if (count > MAX_FILES) { $("dl-sum").textContent = "1時間ごとの値は、一度に「地点数 × 年数」が " + MAX_FILES + " まで選べます（いま " + count + "）。期間を分けるか、「コードで読む」をお使いください。"; $("dl-save").disabled = true; hourSnippets(); return; }
            if (count > 5) $("dl-sum").textContent = count + " 個のファイルを読み込んでいます…";
        }
        if (!view) $("dl-sum").textContent = "読み込んでいます…";
        Promise.all(S.station.map(load)).then(function (sets) {
            if (my !== busy) return;
            var b = build(sets), t = table(b, true, S.wide); view = { b: b, t: t, sets: sets };
            timeline(sets); chart(b); stats(b); preview(t); snippets(); warn(sets);
            var sum = $("dl-sum"); sum.textContent = "";
            sum.appendChild(el("b", { text: t.body.length.toLocaleString() + " 行" }));
            sum.appendChild(document.createTextNode("　" + S.station.map(name).slice(0, 4).join("・") + (S.station.length > 4 ? " ほか" : "") + "　" + toStr(S.from) + " 〜 " + toStr(S.to)));
            $("dl-save").disabled = !t.body.length || !S.items.length;
        }).catch(function (err) {
            if (my !== busy) return;
            $("dl-sum").textContent = err.message; $("dl-save").disabled = true;
        });
    }
    function chips() {
        var box = $("dl-chips"); box.textContent = "";
        S.station.forEach(function (c) {
            var x = el("button", { type: "button", "aria-label": name(c) + "を外す", text: "×", on: function () { S.station = S.station.filter(function (q) { return q !== c; }); render(); $("dl-q").focus(); } });
            box.appendChild(el("span", { "class": "dl-chip" }, [el("span", { text: name(c) }), el("small", { text: (byCode[c] && byCode[c].pref || "").replace(/地方$/, "") }), x]));
        });
    }
    function fields() {
        $("dl-from").value = toStr(S.from); $("dl-to").value = toStr(S.to);
        var box = $("dl-el");
        if (box.dataset.unit !== (S.unit === "hour" ? "h" : "d")) {
            box.dataset.unit = S.unit === "hour" ? "h" : "d"; box.textContent = "";
            E().forEach(function (e) { box.appendChild(el("label", { "class": "dl-opt" }, [el("input", { type: "checkbox", value: e.id }), document.createTextNode(e.ja.replace(/\(.*/, ""))])); });
        }
        document.querySelectorAll("#dl-el input").forEach(function (i) { i.checked = S.items.indexOf(i.value) >= 0; });
        document.querySelectorAll("[name=dl-unit]").forEach(function (i) { i.checked = i.value === S.unit; });
        $("dl-wide").checked = S.wide; $("dl-strict").checked = S.strict;
        $("dl-wide-l").hidden = S.station.length < 2;
    }
    function url() {
        var q = "station=" + S.station.join(",") + "&from=" + toStr(S.from) + "&to=" + toStr(S.to) + "&items=" + S.items.join(",");
        if (S.unit !== "day") q += "&unit=" + S.unit;
        if (S.wide) q += "&wide=1"; if (!S.strict) q += "&all=1";
        history.replaceState(null, "", "?" + q);
    }
    function track(v) { try { if (window.kaiseki) window.kaiseki.event("data", { value: v }); } catch (e) {} }

    /* ---------- 地点を探す ---------- */
    function kata(s) { return s.replace(/[\u3041-\u3096]/g, function (c) { return String.fromCharCode(c.charCodeAt(0) + 0x60); }); }
    var hits = [], at = -1;
    function search() {
        var q = kata($("dl-q").value.trim()).normalize("NFKC"), box = $("dl-hits"); hits = []; at = -1; box.textContent = "";
        if (q) {
            var score = function (s) {
                if (s.name === q || String(s.code) === q || s.amedas === q) return 0;
                if ((s.name || "").indexOf(q) === 0 || (s.kana || "").indexOf(q) === 0) return 1;
                if ((s.pref || "").indexOf(q) === 0) return 2;
                if ((s.name || "").indexOf(q) > 0) return 3;
                return 9;
            };
            // 同じ順位なら、番号が 5 桁の官署、いま観測している地点、記録の長い順
            hits = list.map(function (s) { return [score(s), s]; }).filter(function (p) { return p[0] < 9 && S.station.indexOf(p[1].code) < 0; }).sort(function (a, b) {
                return a[0] - b[0] || (b[1].code > 9999) - (a[1].code > 9999) || b[1].active - a[1].active || (a[1].first < b[1].first ? -1 : 1);
            }).slice(0, 60).map(function (p) { return p[1]; });
            hits.forEach(function (s, i) {
                box.appendChild(el("li", { role: "option", id: "dl-h" + i, "aria-selected": "false", on: function () { add(s); } }, [
                    el("span", { text: s.name + (s.active ? "" : "（廃止）") }), el("small", { text: (s.pref || "") + "　" + s.first.slice(0, 4) + "年〜" + (s.active ? "" : s.last.slice(0, 4) + "年") })]));
            });
            if (!hits.length) box.appendChild(el("li", { text: S.station.some(function (c) { return score(byCode[c]) < 9; }) ? "もう選んでいます" : "見つかりません" }));
        }
        box.hidden = !q; $("dl-q").setAttribute("aria-expanded", String(!!q));
        if (hits.length) move(0);
    }
    function move(i) {
        var li = $("dl-hits").children; if (!hits.length) return;
        at = (i + hits.length) % hits.length;
        for (var k = 0; k < li.length; k++) li[k].setAttribute("aria-selected", String(k === at));
        $("dl-q").setAttribute("aria-activedescendant", "dl-h" + at); li[at].scrollIntoView({ block: "nearest" });
    }
    function add(s) {
        if (S.station.length >= MAX_ST) { $("dl-warn").textContent = "一度に選べるのは " + MAX_ST + " 地点までです。全地点が要るときは、年ごとのファイルをお使いください。"; return; }
        S.station.push(s.code); $("dl-q").value = ""; search(); render();
    }

    /* ---------- 帯で期間を選ぶ ---------- */
    function wireTimeline() {
        var tl = $("dl-tl"), drag = null, timer;
        var yearAt = function (ev) { var r = tl.getBoundingClientRect(); return Math.min(axis.b - 1, Math.max(axis.a, axis.a + Math.floor((ev.clientX - r.left - axis.g) / (r.width - axis.g) * (axis.b - axis.a)))); };
        var set = function (a, b) { S.from = jan1(Math.min(a, b)); S.to = Math.min(jan1(Math.max(a, b) + 1) - 1, S.last); windowBox(); fields(); clearTimeout(timer); timer = setTimeout(render, 120); };
        tl.addEventListener("pointerdown", function (ev) {
            var h = ev.target.dataset && ev.target.dataset.h, y = yearAt(ev);
            drag = h === "from" ? yearOf(S.to) : h === "to" ? yearOf(S.from) : y;
            tl.setPointerCapture(ev.pointerId); if (!h) set(y, y); ev.preventDefault();
        });
        tl.addEventListener("pointermove", function (ev) { if (drag !== null) set(drag, yearAt(ev)); });
        ["pointerup", "pointercancel"].forEach(function (t) { tl.addEventListener(t, function () { drag = null; }); });
        $("dl-win").querySelectorAll("b").forEach(function (h) {
            h.addEventListener("keydown", function (ev) {
                var k = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1, PageDown: -10, PageUp: 10 }[ev.key]; if (!k) return;
                ev.preventDefault(); var a = yearOf(S.from), b = yearOf(S.to);
                if (h.dataset.h === "from") a = Math.min(b, Math.max(axis.a, a + k)); else b = Math.max(a, Math.min(axis.b - 1, b + k));
                set(a, b);
            });
        });
    }

    function wire() {
        $("dl-q").addEventListener("input", search);
        $("dl-q").addEventListener("keydown", function (ev) {
            if (ev.isComposing) return;
            if (ev.key === "ArrowDown") { ev.preventDefault(); move(at + 1); } else if (ev.key === "ArrowUp") { ev.preventDefault(); move(at - 1); }
            else if (ev.key === "Enter" && hits[at]) { ev.preventDefault(); add(hits[at]); }
            else if (ev.key === "Escape") { this.value = ""; search(); }
            else if (ev.key === "Backspace" && !this.value && S.station.length) { S.station.pop(); render(); }
        });
        document.addEventListener("click", function (ev) { if (!ev.target.closest(".dl-find")) $("dl-hits").hidden = true; });
        [["dl-from", "from"], ["dl-to", "to"]].forEach(function (p) {
            $(p[0]).addEventListener("change", function () {
                var d = toDay(this.value); if (d === null) return;
                S[p[1]] = d; if (S.from > S.to) { if (p[1] === "from") S.to = d; else S.from = d; } render();
            });
        });
        document.querySelectorAll("[data-span]").forEach(function (b) {
            b.addEventListener("click", function () {
                S.to = S.last; var y = yearOf(S.last);
                if (b.dataset.span === "1y") S.from = S.last - 364;
                else if (b.dataset.span === "10y") S.from = jan1(y - 9);
                else S.from = Math.min.apply(null, S.station.map(function (c) { return toDay(byCode[c].first); }).concat([S.last]));
                render();
            });
        });
        $("dl-el").addEventListener("change", function () {
            S.items = Array.from(document.querySelectorAll("#dl-el input:checked")).map(function (i) { return i.value; }); render();
        });
        document.querySelectorAll("[name=dl-unit]").forEach(function (i) { i.addEventListener("change", function () {
            var was = S.unit === "hour"; S.unit = i.value;
            if (was !== (S.unit === "hour")) { view = null; S.items = S.unit === "hour" ? ["temp", "precip"] : ["tmax", "tmin", "precip"]; }
            render();
        }); });
        [["dl-wide", "wide"], ["dl-strict", "strict"]].forEach(function (p) { $(p[0]).addEventListener("change", function () { S[p[1]] = this.checked; render(); }); });
        var tabs = Array.from(document.querySelectorAll(".dl-tabs button"));
        var show = function (t) { tabs.forEach(function (b) { var on = b === t; b.setAttribute("aria-selected", String(on)); b.tabIndex = on ? 0 : -1; $(b.getAttribute("aria-controls")).hidden = !on; }); if (t === tabs[0] && view) chart(view.b); };
        tabs.forEach(function (t, i) {
            t.addEventListener("click", function () { show(t); });
            t.addEventListener("keydown", function (ev) { var k = { ArrowRight: 1, ArrowLeft: -1 }[ev.key]; if (k) { var n = tabs[(i + k + tabs.length) % tabs.length]; n.focus(); show(n); } });
        });
        $("dl-save").addEventListener("click", function () {
            var button = this, v = view, unit = S.unit;
            var file = S.station.slice(0, 3).map(name).join("_") + (S.station.length > 3 ? "ほか" : "") + "_" + toStr(S.from) + "_" + toStr(S.to) + (unit === "month" ? "_月別" : unit === "hour" ? "_時別" : "") + ".xlsx";
            button.disabled = true;
            new Promise(function (ok) { ok(window.XlsxWrite.build(sheets(v.b, v.t))); }).then(function (blob) {
                var a = document.createElement("a");
                a.href = URL.createObjectURL(blob); a.download = file;
                document.body.appendChild(a); a.click(); a.remove(); setTimeout(function () { URL.revokeObjectURL(a.href); }, 10000);
                track("save_" + unit);
            }).catch(function (err) { $("dl-warn").textContent = err.message; }).then(function () { button.disabled = false; });
        });
        wireTimeline();
        var rt; window.addEventListener("resize", function () { clearTimeout(rt); rt = setTimeout(function () { if (view) { timeline(view.sets); chart(view.b); } }, 150); });
        $("theme-toggle") && $("theme-toggle").addEventListener("click", function () { setTimeout(function () { if (view) { timeline(view.sets); chart(view.b); } }, 30); });
    }

    var hourly = HBASE ? fetch(HBASE + "index.json").then(function (r) { return r.ok ? r.json() : null; }).catch(function () { return null; }) : Promise.resolve(null);
    Promise.all([fetch(BASE + "stations.json").then(function (r) { if (!r.ok) throw new Error("地点の一覧を読めませんでした（" + r.status + "）"); return r.json(); }), hourly]).then(function (a) {
        var j = a[0]; hindex = a[1]; $("dl-hour").hidden = !hindex;
        list = j.stations; list.forEach(function (s) { byCode[s.code] = s; });
        var p = new URLSearchParams(location.search), last = toDay(list.reduce(function (m, s) { return s.last > m ? s.last : m; }, "")),
            unit = p.get("unit") === "hour" && hindex ? "hour" : p.get("unit") === "month" ? "month" : "day",
            ids = (unit === "hour" ? ELH : EL).map(function (e) { return e.id; });
        S = {
            last: last, unit: unit, wide: p.has("wide"), strict: !p.has("all"),
            station: (p.get("station") || "47662").split(",").map(Number).filter(function (c, i, a) { return byCode[c] && a.indexOf(c) === i; }).slice(0, MAX_ST),
            items: (p.get("items") || (unit === "hour" ? "temp,precip" : "tmax,tmin,precip")).split(",").filter(function (i) { return ids.indexOf(i) >= 0; }),
            to: toDay(p.get("to")), from: toDay(p.get("from"))
        };
        if (S.to === null) S.to = last;
        if (S.from === null) S.from = Math.min(S.to, last - 364);
        if (S.from > S.to) { var t = S.from; S.from = S.to; S.to = t; }
        wire(); render();
    }).catch(function (e) { $("dl-sum").textContent = e.message; });
})();
