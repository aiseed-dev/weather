/**
 * アメダス地点別データの取得。**1 エリア分を 1 ファイルにまとめて** R2 へ置く。
 *
 * deb2 から呼ばれる。cron は持たない。いつ・何を取るかを決めるのは deb2 側に
 * 寄せる（日付の切り替わりや取りこぼしの追跡が 1 箇所で済む）。Worker は
 * 「重い取得を肩代わりする手足」に徹する。
 *
 * なぜ 1 本か（以前は親子 2 本だった）
 * ------------------------------------
 * 親子に分けたのは「1 実行あたりサブリクエスト 50」に 1,286 地点が収まらな
 * かったため。地点ごとに R2 へ置いていた頃の制約で、**エリア単位にまとめた
 * 時点で 1 エリア＝最大 48（fetch 47 ＋ put 1）**になり、分ける理由が消えた。
 *
 * 加えて cf-publish 0.3.1 に Service Binding の対応が無く、親が子を呼ぶ形は
 * この道具ではデプロイできない。1 本なら deb2 がエリアごとに呼ぶだけで済み、
 * 結果もエリア単位で返るので、失敗したエリアだけ呼び直せる。
 *
 * 数の勘定（無料枠）
 * ------------------
 *   サブリクエスト 50/実行 … R2 の put も数に入る
 *     ("A subrequest is any request a Worker makes using the Fetch API or to
 *      Cloudflare services like R2, KV, or D1.")
 *     1 呼び出し 30 地点で切る → fetch 30 ＋ put 1 ＝ 31
 *   実行 10 万/日 … 64 エリア × 144 回 ＝ 9,216/日
 *   R2 Class A 100 万/月 … 64 × 144 × 30 ＝ 27.6 万/月
 *   CPU 10ms … 復号しない（下記）
 *
 * 本文は原則として復号しない
 * --------------------------
 * 気象庁のペイロードをバイト列のまま `{"11001":<生>,"16001":<生>}` と連結する
 * だけにする。文字列に直すと UTF-8 の復号と再符号化で 2 往復ぶん余計に食う。
 * 既存を読んで併合することはしない。**分けて書くならファイルを分ける。**
 * 読む側（weatherlib/pointstore.py）はブロック配下の *.json をすべて見て
 * 地点を寄せ集めるので、1 エリアが何本に分かれていても構わない。
 *
 * R2 レイアウト:
 *   point/{YYYYMMDD}/{HH}/{area_code}.json
 *   地点が多い県は分けて置く: {area_code}-1.json / -2.json
 *
 * **日付を最上位に置く。** 半月分を NetCDF へ封入したあと生 JSON を消す運用で、
 * 日付が上なら 1 階層の削除で済む。
 *
 * **3 時間ブロック（HH = 00/03/…/21）もキーに残す。** 日単位のキーに書くと、
 * 15 時台の取得が 12 時台までの内容を消してしまう。ブロックごとに分けて
 * おけば、上書きだけで正しく貯まる。
 *
 * 大きさ（実測 2026-08-29 / 東京 44132）: 1 スロット約 528 バイト × 18 スロット
 * ＝ 1 地点 1 ブロック約 9.5KB。エリア 1 本は平均 190KB・最大 450KB。
 *
 * 置いたものを呼び手にも返す（"echo": true）
 * ------------------------------------------
 * deb2 は実況ページを作るために同じデータを手元に要る。R2 から取り寄せると
 * バケットの公開設定と 2 度目の取得が要るので、置いたバイト列をそのまま
 * 応答の本文で返す。集計は応答ヘッダ（X-Stored / X-Missing / X-Error /
 * X-Written）で返し、本文は R2 に置いたものと 1 バイトも違わない。
 * 1 地点も取れなかったとき（何も置かないとき）は本文を空にする。
 *
 * 過去の気象データのページ（POST /etrn）
 * ----------------------------------------
 * 時別の平年値の材料。下の etrn() を参照。R2 では etrn/ の下に置く。
 *
 * POST /obsdl（Bearer TOKEN）
 *   過去の気象データ・ダウンロードの中継。地点の一覧と、決めた項目の日別・時別の観測値だけ。下の obsdl() を参照。
 *
 * デプロイ（ユーザー実行。合言葉は環境変数から読まれ、表示されない）:
 *   TOKEN=... cf-publish worker deploy . --secret TOKEN --workers-dev
 */

const JMA = "https://www.jma.go.jp/bosai/amedas/data/point";
// 過去の気象データ（etrn）の表示ページ。/etrn で取るのはここだけ（下の ETRN_PAGE に合うもの）
const ETRN = "https://www.data.jma.go.jp/stats/etrn/view/";
const ETRN_PAGE = /^(hourly_s1|hourly_a1|daily_s1|daily_a1|nml_sfc_d)\.php\?[A-Za-z0-9_=&.-]{1,200}$/;
const ETRN_KEY = /^[A-Za-z0-9_\/.-]{1,160}$/;
const UA = "WeatherStaticFetcher/0.1 (site migration; contact: saki@yniji.net)";
// 過去の気象データ・ダウンロード（obsdl）。/obsdl で中継するのは、地点の一覧（府県ごと）と
// 1 地点ずつの観測値（下の OBSDL_ELEMENTS の項目）だけ。依頼の書式はここで組み立てるので、ほかの物は取れない
const OBSDL = "https://www.data.jma.go.jp/risk/obsdl/";
const OBSDL_STID = /^[sa]\d{4,5}$/;
// 中継してよい項目と、1 つにつき増える列の数の上限（値・現象なし情報・品質・均質番号。風は風向の値と品質も）
const OBSDL_ELEMENTS = {
  day: { 101: 4, 201: 4, 202: 4, 203: 4, 401: 4 },
  hour: { 101: 4, 201: 3, 301: 5, 401: 4, 503: 4, 601: 3, 605: 3 },
};
const OBSDL_MAX_VALUES = 200000;
const OBSDL_MAX_YEARS = 7;     // 1 回の上限はおよそ 20 万の値。品質・均質番号の列も数えられ、時別値は 7 年まで
const CONCURRENCY = 6;      // Workers の同時接続上限に合わせる
const MAX_STATIONS = 49;    // fetch N + put 1 ≤ 50

const enc = new TextEncoder();

/** 1 地点の 3 時間ブロックを取る。本文はバイト列のまま返す。 */
async function fetchOne(code, day, hour) {
  const res = await fetch(`${JMA}/${code}/${day}_${hour}.json`, {
    headers: { "User-Agent": UA },
  });
  // 404 は正常に起こりうる（そのブロックがまだ無い／その地点が休止中）
  if (res.status === 404) return { code, state: "missing" };
  if (!res.ok) return { code, state: "error" };
  return { code, state: "stored", body: new Uint8Array(await res.arrayBuffer()) };
}

/** 取れた地点を 1 つの JSON オブジェクトに連結する（復号しない）。 */
function combine(parts) {
  const chunks = [];
  let size = 0;
  const push = (u8) => { chunks.push(u8); size += u8.length; };

  push(enc.encode("{"));
  let first = true;
  for (const p of parts) {
    if (p.state !== "stored") continue;
    push(enc.encode(`${first ? "" : ","}"${p.code}":`));
    push(p.body);
    first = false;
  }
  push(enc.encode("}"));

  const out = new Uint8Array(size);
  let at = 0;
  for (const c of chunks) { out.set(c, at); at += c.length; }
  return out;
}


async function handle(env, name, stations, day, hour) {
  const parts = new Array(stations.length);
  let i = 0;
  const worker = async () => {
    while (i < stations.length) {
      const n = i++;
      try {
        parts[n] = await fetchOne(stations[n], day, hour);
      } catch (_) {
        parts[n] = { code: stations[n], state: "error" };
      }
    }
  };
  await Promise.all(Array.from({ length: Math.min(CONCURRENCY, stations.length) },
                               worker));

  const tally = { stored: 0, missing: 0, error: 0 };
  for (const p of parts) tally[p.state]++;

  // 1 地点も取れなければ置かない。空の {} で上書きすると、直前まで取れていた
  // 内容を消してしまう（気象庁側の一時的な不調で全滅することがある）
  if (tally.stored === 0) return { result: { name, ...tally, written: 0 }, bytes: null };

  const bytes = combine(parts);
  await env.AMEDAS.put(`point/${day}/${hour}/${name}.json`, bytes, {
    httpMetadata: {
      contentType: "application/json; charset=utf-8",
      // 進行中のブロックは上書きされ続けるので短命にする
      cacheControl: "public, max-age=600",
    },
  });
  return { result: { name, ...tally, written: 1 }, bytes };
}

/**
 * 過去の気象データ（etrn）のページを 1 枚取って R2 に置き、呼び手にも返す。
 *
 * 時別の平年値の材料（build_hourly_normals.py の --via-worker）。気象庁へは
 * Cloudflare から取りに行くので、取得が気象庁に止められても deb2 の定常の取得
 * （実況・予報）は巻き込まれない。間隔（1.5 秒に 1 件）は deb2 側が守る。
 *
 *   POST /etrn  {"page": "hourly_s1.php?prec_no=44&block_no=47662&year=2019&month=7&day=3",
 *                "key": "hourly/47662/47662_20190703.html"}
 *   → 本文は気象庁のページそのまま。X-Status に気象庁の HTTP ステータス。
 *     200 のときだけ R2 の etrn/{key} に置く（X-Written: 1）
 *
 * サブリクエストは fetch 1 ＋ put 1。
 */
/**
 * 過去の気象データ・ダウンロードの中継（時別の平年値の材料。気象庁へは Cloudflare から行く）。
 *   {kind: "station", pd: 府県番号}            → 地点の一覧（JSON）
 *   {kind: "hourly", stid: "s47412", from, to} → その地点の from 年 1 月 1 日〜to 年 12 月 31 日の気温の時別値（CSV）
 *   {kind: "obs", unit: "day"|"hour", stid, elements: ["101"], from: "1976-01-01", to: "2026-11-30"}
 *                                              → その地点・項目・期間の観測値（CSV）。値の数が上限に収まるものだけ
 * 本文は受け取ったまま流す（R2 には置かない。全地点で数 GB になるため）。X-Status は気象庁の状態。
 */
async function obsdl(request) {
  let body;
  try {
    body = await request.json();
  } catch (_) {
    return new Response("bad request", { status: 400 });
  }
  const { kind, pd, stid, from, to } = body || {};
  let path, form;
  if (kind === "station" && Number.isInteger(pd) && pd >= 1 && pd <= 99) {
    path = "top/station";
    form = { pd: String(pd), format: "json" };
  } else if (kind === "hourly" && OBSDL_STID.test(stid || "") && Number.isInteger(from) && Number.isInteger(to)
             && from >= 1961 && to >= from && to - from + 1 <= OBSDL_MAX_YEARS && to <= 2100) {
    path = "show/table";
    form = {
      stationNumList: JSON.stringify([stid]), aggrgPeriod: "9", elementNumList: JSON.stringify([["201", ""]]),
      interAnnualType: "1", ymdList: JSON.stringify([String(from), String(to), "1", "12", "1", "31"]),
      option: JSON.stringify({ list: ["obs"], nyear: 0 }), downloadFlag: "true", rmkFlag: "1",
      disconnectFlag: "1", youbiFlag: "0", fukenFlag: "0", kijiFlag: "0", csvFlag: "1",
      jikantaiFlag: "0", jikantaiList: "[1,24]", ymdLiteral: "1",
    };
  } else if (kind === "obs" && OBSDL_STID.test(stid || "") && OBSDL_ELEMENTS[body.unit]) {
    const allowed = OBSDL_ELEMENTS[body.unit];
    const els = Array.isArray(body.elements) ? body.elements.map(String) : [];
    const ymd = /^(\d{4})-(\d{2})-(\d{2})$/;
    const a = ymd.exec(from || ""), z = ymd.exec(to || "");
    const days = a && z ? (Date.parse(to) - Date.parse(from)) / 86400000 + 1 : NaN;
    const values = days * (body.unit === "hour" ? 24 : 1) * els.reduce((n, e) => n + (allowed[e] || NaN), 0);
    if (!els.length || !(days >= 1) || !(values <= OBSDL_MAX_VALUES)) {
      return new Response("obs: 項目か期間が正しくないか、1 回の量を超えている", { status: 400 });
    }
    path = "show/table";
    form = {
      stationNumList: JSON.stringify([stid]), aggrgPeriod: body.unit === "hour" ? "9" : "1",
      elementNumList: JSON.stringify(els.map((e) => [e, ""])), interAnnualType: "1",
      ymdList: JSON.stringify([a[1], z[1], a[2], z[2], a[3], z[3]].map((v) => String(Number(v)))),
      option: JSON.stringify({ list: ["obs"], nyear: 0 }), downloadFlag: "true", rmkFlag: "1",
      disconnectFlag: "1", youbiFlag: "0", fukenFlag: "0", kijiFlag: "0", csvFlag: "1",
      jikantaiFlag: "0", jikantaiList: "[1,24]", ymdLiteral: "1",
    };
  } else {
    return new Response("kind が station（pd）・hourly（stid・from・to）・obs で要る", { status: 400 });
  }
  let res;
  try {
    res = await fetch(OBSDL + path, {
      method: "POST", body: new URLSearchParams(form),
      headers: { "User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded" },
    });
  } catch (e) {
    return new Response(String(e), { status: 502, headers: { "X-Status": "0" } });
  }
  return new Response(res.body, {
    status: res.status === 200 ? 200 : 502,
    headers: { "Content-Type": res.headers.get("Content-Type") || "application/octet-stream",
               "Content-Disposition": res.headers.get("Content-Disposition") || "",
               "X-Status": String(res.status) },
  });
}

async function etrn(request, env) {
  let body;
  try {
    body = await request.json();
  } catch (_) {
    return new Response("bad request", { status: 400 });
  }
  const { page, key } = body || {};
  if (!ETRN_PAGE.test(page || "") || !ETRN_KEY.test(key || "") || key.includes("..")) {
    return new Response("page（etrn の表示ページ）と key が要る", { status: 400 });
  }
  let res;
  try {
    res = await fetch(ETRN + page, { headers: { "User-Agent": UA } });
  } catch (e) {
    return new Response(String(e), { status: 502, headers: { "X-Status": "0" } });
  }
  const bytes = new Uint8Array(await res.arrayBuffer());
  let written = 0;
  if (res.status === 200 && bytes.length) {
    await env.AMEDAS.put(`etrn/${key}`, bytes, {
      httpMetadata: { contentType: "text/html; charset=utf-8" },
    });
    written = 1;
  }
  return new Response(bytes, {
    status: res.status === 200 ? 200 : 502,
    headers: { "Content-Type": "text/html; charset=utf-8",
               "X-Status": String(res.status), "X-Written": String(written) },
  });
}

export default {
  /**
   * deb2 からの呼び出し口。エリアと地点は**呼ぶ側が渡す** — Worker が
   * 地点表を読みに行かないので、地点の増減も deb2 の一存で反映できる
   * （Worker の再デプロイが要らない）。
   *
   *   POST /fetch
   *   {"day":"20260829","hour":"15","name":"岩手-1","stations":["33006", …],
   *    "echo": true}
   *
   *   echo なし … 本文は集計の JSON
   *   echo あり … 本文は R2 に置いたバイト列、集計は X-* ヘッダ
   */
  async fetch(request, env) {
    const path = new URL(request.url).pathname;
    if (request.method !== "POST" || !["/fetch", "/etrn", "/obsdl"].includes(path)) {
      return new Response("not found", { status: 404 });
    }
    if (!env.TOKEN || request.headers.get("Authorization") !== `Bearer ${env.TOKEN}`) {
      return new Response("forbidden", { status: 403 });
    }
    if (path === "/etrn") return etrn(request, env);
    if (path === "/obsdl") return obsdl(request);
    let body;
    try {
      body = await request.json();
    } catch (_) {
      return new Response("bad request", { status: 400 });
    }
    // name は置き先のファイル名（"岩手" か "岩手-1"）。分割は呼ぶ側が決める。
    const { name, stations, day, hour, echo } = body || {};
    if (!name || /[/\\]/.test(name) || !Array.isArray(stations) || !stations.length
        || !/^\d{8}$/.test(day || "") || !/^\d{2}$/.test(hour || "")) {
      return new Response("name と stations(配列) と day(YYYYMMDD) と hour(HH) が要る",
                          { status: 400 });
    }
    // 黙って欠けるより、受け取れない依頼は断る
    if (stations.length > MAX_STATIONS) {
      return new Response(`地点が多すぎます（${stations.length}）。`
                          + `fetch N + put 1 で 50 まで、つまり ${MAX_STATIONS} 地点まで`,
                          { status: 400 });
    }
    try {
      const { result, bytes } = await handle(env, name, stations, day, hour);
      if (!echo) return Response.json({ ok: 1, ...result });
      return new Response(bytes, {
        headers: {
          "Content-Type": "application/json; charset=utf-8",
          "X-Stored": String(result.stored),
          "X-Missing": String(result.missing),
          "X-Error": String(result.error),
          "X-Written": String(result.written),
        },
      });
    } catch (e) {
      return new Response(String(e), { status: 500 });
    }
  },
};
