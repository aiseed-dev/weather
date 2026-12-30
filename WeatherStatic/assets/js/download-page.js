/*
 * /data/download/ の動き: Excel と NetCDF の切り替えと、地点を探すところ。
 * ファイルへのリンクは頁の HTML にあるので、このスクリプトが無くても落とせる。
 */
(function () {
    "use strict";
    var root = document.getElementById("dlp");
    if (!root) return;
    var $ = function (id) { return document.getElementById(id); };

    var buttons = root.querySelectorAll("button[data-pick]");
    function pick(fmt) {
        root.dataset.fmt = fmt;
        buttons.forEach(function (b) { b.setAttribute("aria-pressed", String(b.dataset.pick === fmt)); });
    }
    buttons.forEach(function (b) { b.addEventListener("click", function () { pick(b.dataset.pick); }); });
    if (buttons.length) { $("dlp-fmt").hidden = false; pick("xlsx"); }

    var search = $("dlp-search");
    if (!search) return;
    var HBASE = root.dataset.hourly, list = null, byCode = {}, hourly = null, shown = 0;
    search.hidden = false;

    function el(tag, attrs, kids) {
        var e = document.createElement(tag);
        Object.keys(attrs || {}).forEach(function (k) { if (k === "text") e.textContent = attrs[k]; else e.setAttribute(k, attrs[k]); });
        (kids || []).forEach(function (c) { e.appendChild(c); });
        return e;
    }
    function link(href, label, size, ev, cls) {
        var a = el("a", { href: href, "data-ev": ev, download: "", "class": "dlf" + (cls ? " " + cls : ""), text: label });
        if (size) a.appendChild(el("small", { text: size }));
        return a;
    }
    function load() {
        if (!list) list = fetch("stations.json").then(function (r) {
            if (!r.ok) throw new Error("地点の一覧を読めませんでした（" + r.status + "）");
            return r.json();
        }).then(function (rows) { rows.forEach(function (s) { byCode[s[0]] = s; }); return rows; })
            .catch(function (e) { list = null; $("dlp-station").textContent = e.message; throw e; });
        return list;
    }
    function loadHourly() {
        if (!hourly) hourly = !HBASE ? Promise.resolve(null) : fetch(HBASE + "index.json")
            .then(function (r) { return r.ok ? r.json() : null; }).catch(function () { return null; });
        return hourly;
    }
    function show(code, move) {
        var turn = ++shown;
        return load().then(function () {
            var s = byCode[code], box = $("dlp-station");
            if (!s || turn !== shown) return;
            box.textContent = "";
            box.appendChild(el("h4", { text: s[1] + (s[3] ? "（" + s[3] + "）" : "") + (s[4] ? "" : "（廃止）") }));
            box.appendChild(el("p", { "class": "dlp-note", text: "地点番号 " + s[0] + "・日別値は " + s[5] + " 〜 " + s[6] }));
            var daily = el("div", { "class": "dlp-files" });     // 片方の形しか無い地点では、切り替えに関係なく出す
            if (s[8]) daily.appendChild(link("/data/daily/stations/" + s[0] + ".xlsx", "日別値の全期間 Excel", s[8], "dl_station_xlsx", s[7] ? "f-x" : ""));
            if (s[7]) daily.appendChild(link("/data/daily/stations/" + s[0] + ".nc", "日別値の全期間 NetCDF", s[7], "dl_station_nc", s[8] ? "f-n" : ""));
            box.appendChild(daily);
            var hours = el("div");
            box.appendChild(hours);
            // 時別の NetCDF と Excel（R2）。s[9]〜s[11] = NetCDF の大きさ、Excel の大きさ、期間
            if (s[9]) {
                hours.appendChild(el("h4", { text: "1 時間ごとの値（全期間 " + s[11] + "）" }));
                var files = el("div", { "class": "dlp-files" });
                var at = HBASE + "stations/" + s[0];
                if (s[10]) files.appendChild(link(at + ".xlsx", "1 時間ごとの全期間 Excel", s[10], "dl_hourly_station_xlsx", "f-x"));
                files.appendChild(link(at + ".nc", "1 時間ごとの全期間 NetCDF", s[9], "dl_hourly_station_nc", s[10] ? "f-n" : ""));
                hours.appendChild(files);
                return;
            }
            // files.json が読めていないか、この地点が無いときは、年ごとの CSV
            loadHourly().then(function (index) {
                var got = index && index.stations && index.stations[s[0]];
                if (!got || turn !== shown) return;
                var years = {};
                Object.keys(got).forEach(function (e) {
                    got[e].forEach(function (span) { for (var y = span[0]; y <= span[1]; y++) years[y] = true; });
                });
                var ys = Object.keys(years).sort().reverse();
                if (!ys.length) return;
                hours.appendChild(el("h4", { text: "1 時間ごとの値（CSV、gzip 圧縮。年ごと）" }));
                hours.appendChild(el("div", { "class": "dlp-grid" }, ys.map(function (y) {
                    return link(HBASE + s[0] + "/" + y + ".csv.gz", y + "年", "", "dl_station_hourly");
                })));
            });
            if (move) $("dlp-places").scrollIntoView();
        }).catch(function () {});
    }
    function find() {
        var q = search.value.trim(), out = $("dlp-found");
        if (!q) { out.textContent = ""; return; }
        load().then(function (rows) {
            if (q !== search.value.trim()) return;
            // よみはカタカナで入っているので、ひらがなで探しても見つかるようにする
            var kana = q.replace(/[ぁ-ゖ]/g, function (c) { return String.fromCharCode(c.charCodeAt(0) + 0x60); });
            var hit = rows.filter(function (s) { return s[1].indexOf(q) >= 0 || s[2].indexOf(kana) >= 0 || s[3].indexOf(q) === 0 || String(s[0]) === q; });
            hit.sort(function (a, b) { return b[4] - a[4] || (b[1] === q) - (a[1] === q); });
            out.textContent = "";
            hit.slice(0, 30).forEach(function (s) {
                var b = el("button", { type: "button", text: s[1] + (s[3] ? "（" + s[3] + "）" : "") + (s[4] ? "" : "・廃止") });
                b.addEventListener("click", function () {
                    history.replaceState(null, "", "#station=" + s[0]);
                    out.textContent = "";
                    show(s[0]);
                });
                out.appendChild(b);
            });
            if (!hit.length) out.textContent = "見つかりません。名前か、よみか、地点番号で探せます。";
            else if (hit.length > 30) out.appendChild(el("span", { "class": "dlp-note", text: "ほか " + (hit.length - 30) + " 地点" }));
        }).catch(function () {});
    }
    search.addEventListener("input", find);
    search.addEventListener("focus", function () { load().catch(function () {}); });

    function fromHash() {
        var m = /^#station=(\d+)$/.exec(location.hash);
        if (m) show(Number(m[1]), true);
    }
    window.addEventListener("hashchange", fromHash);
    fromHash();
})();
