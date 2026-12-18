// 挑片網頁。手機片段用一般影片，360 用 Photo Sphere Viewer（psv.js 是打包好的 5.15.1，不用改）
const $ = q => document.querySelector(q), FOV = 140, LO = 80, HI = 172, MIN = .5;
const rad = d => d * Math.PI / 180, deg = r => r * 180 / Math.PI, clamp = (x, a, b) => Math.min(b, Math.max(a, x)), r1 = x => Math.round(x * 10) / 10;
const wrap = d => ((d + 180) % 360 + 360) % 360 - 180;
// 和輸出程式同一種投影：鏡頭退到球面上看，鏡頭角度是畫面視角的一半
const toCam = h => deg(2 * Math.atan(Math.tan(rad(h) / 4) * 16 / 9));
const CLO = toCam(LO), CHI = toCam(HI), zoomOf = h => (CHI - toCam(h)) / (CHI - CLO) * 100;

const KEY = "ski-pick:" + document.documentElement.dataset.page, v360 = $("#v360"), flat = $("#flat"), set = new Map(), touched = new Set(), blobs = new Map();
let all = [], at = 0, vid = flat, db = null, ready = false, only = false, slow = false, viewer, media = 0, saveT, dragging = false, want = true, token = 0, shown = false, show = "全部";
const clip = () => all[at], S = () => set.get(clip().id), is360 = () => clip()?.k === "360";
const fresh = p => ({ id: p.id, v: p.v || "", yaw: 0, tilt: p.pitch, hfov: FOV, in: p.in, out: p.out, before: false, after: false, open: false });

const say = t => { $("#state").textContent = t };
const local = un => { try { localStorage.setItem(KEY, JSON.stringify({ un, set: [...set.values()], at })) } catch { /* 沒有本機儲存也能用 */ } };
let chain = Promise.resolve(), pending = 0;
function put(id) {
  local(!db);
  if (!db || !ready) { touched.add(id); say(ready ? "暫存在這台裝置" : "連線中"); return }
  pending++; say("儲存中");
  const v = { ...set.get(id) };
  chain = chain.then(() => db.doc("picks/" + id).set(v)).then(() => { if (!--pending) say("已儲存") }, () => { pending--; touched.add(id); local(true); say("沒存成功，請按「複製結果」") });
}
function changed(now) { const id = clip().id; clearTimeout(saveT); if (now) { saveT = null; put(id) } else saveT = setTimeout(() => { saveT = null; put(id) }, 600); ui() }
const flush = () => { if (saveT) { clearTimeout(saveT); saveT = null; put(clip().id) } };

const elev = t => { const e = clip().el, x = clamp(t * 10, 0, e.length - 1), i = Math.floor(x); return e[i] + ((e[i + 1] ?? e[i]) - e[i]) * (x - i) };
function apply() {
  if (!is360() || !viewer) return;
  const s = S();
  viewer.rotate({ yaw: rad(s.yaw), pitch: rad(clamp(elev(media) + s.tilt, -60, 45)) }); viewer.zoom(zoomOf(s.hfov));
}
// 放大縮小時人物留在畫面同一個位置
function zoomTo(h) {
  h = clamp(h, LO, HI);
  const s = S(), k = Math.tan(rad(h) / 4) / Math.tan(rad(s.hfov) / 4), f = a => deg(2 * Math.atan(Math.tan(rad(a) / 2) * k));
  s.tilt = clamp(f(s.tilt), -60, 70); if (Math.abs(s.yaw) < 90) s.yaw = f(s.yaw);
  s.hfov = h;
}
function tick() {
  if (!shown) return;
  const s = S(), a = only ? s.in : 0, b = only ? s.out : clip().dur;
  if (!vid.paused && !dragging && !vid.seeking && (vid.currentTime >= b - .04 || vid.currentTime < a - .2)) vid.currentTime = a;
  if (!vid.requestVideoFrameCallback) media = vid.currentTime;
  $("#now").style.left = clamp(vid.currentTime / clip().dur * 100, 0, 100) + "%";
}
function loop() { tick(); requestAnimationFrame(loop) }
function frame(_, m) { media = m.mediaTime; v360.requestVideoFrameCallback(frame) }

function ui() {
  const p = clip(), s = S(), n = all.filter(x => set.get(x.id).v).length, w = all.filter(x => set.get(x.id).v === "want").length, x5 = is360();
  $("#ttl").textContent = p.m || `${p.y}片段`;
  $("#sub").textContent = `${at + 1}/${all.length}　#${p.id.slice(1)}　${p.d}　${p.y}${p.me ? "" : "　不確定是不是你"}`;
  $("#kind").textContent = p.k; $("#kind").hidden = false;
  $("#stage").classList.toggle("turn", x5); $("#fov").style.visibility = x5 ? "" : "hidden"; $("#reset").hidden = !x5;
  $("#zoom").value = LO + HI - s.hfov; $("#deg").textContent = `視角 ${Math.round(s.hfov)}°`;
  $("#tip").textContent = p.marks.length ? "黃點是動作大的地方" : "拖兩端選起訖";
  const x = t => t / p.dur * 100 + "%";
  $("#sel").style.left = x(s.in); $("#sel").style.width = (s.out - s.in) / p.dur * 100 + "%";
  for (const [q, t] of [["#hin", s.in], ["#hout", s.out]]) { const h = $(q); h.style.left = x(t); h.setAttribute("aria-valuenow", r1(t)); h.setAttribute("aria-valuemax", p.dur); h.setAttribute("aria-valuetext", r1(t) + " 秒") }
  $("#len").textContent = `${r1(p.a + s.in).toFixed(1)} 到 ${r1(p.a + s.out).toFixed(1)} 秒，共 ${r1(s.out - s.in).toFixed(1)} 秒`;
  for (const [q, on] of [["#bw", s.v === "want"], ["#bn", s.v === "no"], ["#before", s.before], ["#after", s.after], ["#first", s.open], ["#only", only], ["#slow", slow]]) $(q).setAttribute("aria-pressed", on);
  $("#before").hidden = p.a < .5; $("#after").hidden = p.a + p.dur > p.total - .5;
  $("#prev").disabled = !at; $("#next").disabled = at === all.length - 1;
  $("#count").textContent = `決定了 ${n}/${all.length}，想要 ${w} 段`;
  $("#play").textContent = vid.paused ? "播放" : "暫停";
}
function marks() { $("#marks").replaceChildren(...clip().marks.map(t => { const i = document.createElement("i"); i.style.left = t / clip().dur * 100 + "%"; return i })) }
const blob = id => { if (!blobs.has(id)) blobs.set(id, fetch(`v/${id}.mp4`).then(r => { if (!r.ok) throw new Error(r.status); return r.blob() }).then(b => URL.createObjectURL(new Blob([b], { type: "video/mp4" }))).catch(e => { blobs.delete(id); throw e })); return blobs.get(id) };
const play = () => vid.play().then(() => { $("#tap").hidden = true }, e => { if (e.name === "NotAllowedError") $("#tap").hidden = false });
const rate = () => { vid.defaultPlaybackRate = vid.playbackRate = slow ? .4 : 1 };

async function open(i) {
  flush(); at = clamp(i, 0, all.length - 1); shown = false; tips.clear(); local(!db || !ready || touched.size > 0);
  const my = ++token, id = clip().id, msg = $("#wait"), x5 = is360();
  v360.pause(); flat.pause(); vid = x5 ? v360 : flat;
  ui(); marks(); msg.textContent = "載入中"; msg.hidden = false; $("#tap").hidden = true;
  flat.hidden = x5; $("#view").hidden = !x5;
  for (const [k, u] of blobs) if (Math.abs(all.findIndex(p => p.id === k) - at) > 2) { blobs.delete(k); u.then(URL.revokeObjectURL, () => {}) }
  try {
    const u = await blob(id); if (my !== token) return;
    const v = vid;
    await new Promise((ok, no) => { v.onloadeddata = ok; v.onerror = no; v.src = u; v.load() });
    if (my !== token) return;
    media = only ? S().in : 0; if (media) v.currentTime = media;
    rate();
    if (x5 && !viewer) await start();
    if (my !== token) return;
    shown = true; apply(); msg.hidden = true; if (want) play(); ui();
    for (const n of [at + 1, at - 1]) if (all[n]) blob(all[n].id).catch(() => {});
  } catch (e) { if (my === token) { msg.hidden = false; msg.textContent = x5 && !viewer ? "這個瀏覽器不能顯示 360 影片，請換一段" : "影片載入失敗，請換一段再回來" } console.error(e) }
}
let starting;
const start = () => starting ??= (async () => {
  const { Viewer, EquirectangularVideoAdapter: A, VideoPlugin } = await import("./psv.js");
  const wait = A.prototype.__videoLoadPromise; // 先用已載入的影片，不必等 metadata 事件
  A.prototype.__videoLoadPromise = function (v) { return v.readyState >= 1 ? Promise.resolve() : wait.call(this, v) };
  const v = new Viewer({
    container: $("#view"), adapter: A.withConfig({ shader: true, muted: true }), panorama: { source: v360 },
    plugins: [VideoPlugin.withConfig({ progressbar: false, bigbutton: false })], navbar: false, mousemove: false, mousewheel: false, fisheye: 2, minFov: CLO, maxFov: CHI,
    defaultZoomLvl: zoomOf(FOV), keyboard: false, loadingTxt: "", defaultTransition: null,
  });
  await new Promise((ok, no) => { v.addEventListener("ready", ok, { once: true }); v.addEventListener("panorama-error", e => no(e.error), { once: true }) });
  viewer = v; if (v360.requestVideoFrameCallback) v360.requestVideoFrameCallback(frame);
  v.addEventListener("before-render", () => { if (shown) apply() });
})().catch(e => { starting = null; throw e });

// 拖曳：畫面跟著手指走；兩指：照手指距離等比例縮放。只有 360 能轉
const stage = $("#stage"), tips = new Map();
const hold = () => { const p = [...tips.values()], n = p.length; return { x: p.reduce((a, q) => a + q[0], 0) / n, y: p.reduce((a, q) => a + q[1], 0) / n, d: n > 1 ? Math.hypot(p[0][0] - p[1][0], p[0][1] - p[1][1]) : 0 } };
stage.onpointerdown = e => { if (!shown || !is360() || e.target.closest("button") || tips.size > 1) return; e.preventDefault(); stage.setPointerCapture(e.pointerId); tips.set(e.pointerId, [e.clientX, e.clientY]) };
stage.onpointermove = e => {
  if (!tips.has(e.pointerId) || !shown) return;
  const a = hold(); tips.set(e.pointerId, [e.clientX, e.clientY]);
  const b = hold(), s = S(), k = deg(4 * Math.tan(rad(s.hfov) / 4) / stage.clientWidth);
  if (a.d > 20 && b.d > 20) zoomTo(deg(4 * Math.atan(Math.tan(rad(s.hfov) / 4) * a.d / b.d)));
  s.yaw = wrap(s.yaw - (b.x - a.x) * k); s.tilt = clamp(s.tilt + (b.y - a.y) * k, -60, 70);
  apply(); changed();
};
stage.onpointerup = stage.onpointercancel = e => tips.delete(e.pointerId);
stage.addEventListener("wheel", e => { if (!shown || !is360()) return; e.preventDefault(); zoomTo(S().hfov * (1 + clamp(e.deltaY, -60, 60) / 800)); apply(); changed() }, { passive: false });

const toggle = () => { want = vid.paused; if (want) play(); else vid.pause() };
$("#play").onclick = flat.onclick = toggle;
$("#tap").onclick = () => { want = true; play() };
for (const v of [v360, flat]) v.onplay = v.onpause = () => { if (all.length) ui() };
$("#slow").onclick = () => { slow = !slow; rate(); ui() };
$("#only").onclick = () => { only = !only; if (only) vid.currentTime = S().in; ui() };
$("#reset").onclick = () => { Object.assign(S(), { yaw: 0, tilt: clip().pitch, hfov: FOV }); apply(); changed(true) };
$("#zoom").oninput = e => { if (!shown) return; zoomTo(LO + HI - e.target.value); apply(); changed() };
for (const k of ["before", "after"]) $("#" + k).onclick = () => { S()[k] = !S()[k]; changed(true) };
$("#first").onclick = () => { const s = S(); s.open = !s.open; if (s.open) s.v = "want"; changed(true) };
const mark = v => { const s = S(); s.v = s.v === v ? "" : v; if (s.v !== "want") s.open = false; changed(true); if (s.v && at < all.length - 1) open(at + 1) };
$("#bw").onclick = () => mark("want"); $("#bn").onclick = () => mark("no");
$("#prev").onclick = () => open(at - 1); $("#next").onclick = () => open(at + 1);

const line = $("#line"), seek = t => { vid.currentTime = clamp(t, 0, clip().dur - .05) };
function move(k, t) { const s = S(), d = clip().dur; if (k === "in") s.in = r1(clamp(t, 0, s.out - MIN)); else s.out = Math.min(d, r1(clamp(t, s.in + MIN, d))); seek(s[k] - (k === "out" ? .05 : 0)); changed() }
line.onpointerdown = e => {
  if (!shown) return; e.preventDefault();
  const b = line.getBoundingClientRect(), x = c => clamp((c - b.left) / b.width, 0, 1) * clip().dur, k = e.target.closest("[data-k]")?.dataset.k;
  const run = !vid.paused, off = k ? x(e.clientX) - S()[k] : 0; dragging = true; vid.pause(); line.setPointerCapture(e.pointerId);
  const go = c => k ? move(k, x(c) - off) : seek(x(c));
  if (!k) go(e.clientX);
  line.onpointermove = m => go(m.clientX);
  line.onpointerup = line.onpointercancel = () => { line.onpointermove = line.onpointerup = line.onpointercancel = null; dragging = false; if (run) play() };
};
for (const k of ["in", "out"]) $("#h" + k).onkeydown = e => { const d = { ArrowLeft: -.1, ArrowRight: .1 }[e.key]; if (d) { e.preventDefault(); move(k, S()[k] + d) } };

// 全部片段：一眼看完，點一張就跳過去
const list = $("#list"), FILTER = { 全部: () => true, 還沒看: s => !s.v, 想要: s => s.v === "want", 不要: s => s.v === "no" };
function grid() {
  $("#bar").replaceChildren(...Object.keys(FILTER).map(k => { const b = document.createElement("button"); b.textContent = `${k} ${all.filter(p => FILTER[k](set.get(p.id))).length}`; b.setAttribute("aria-pressed", show === k); b.onclick = () => { show = k; grid() }; return b }), Object.assign(document.createElement("button"), { textContent: "關閉", onclick: () => list.close() }));
  $("#grid").replaceChildren(...all.map((p, i) => [p, i]).filter(([p]) => FILTER[show](set.get(p.id))).map(([p, i]) => {
    const s = set.get(p.id), b = document.createElement("button"), w = document.createElement("span"), m = new Image(), t = document.createElement("b");
    b.className = s.v; m.src = `t/${p.id}.jpg`; m.alt = ""; m.loading = "lazy";
    t.textContent = (s.open ? "開場" : { want: "想要", no: "不要" }[s.v] || p.k); w.append(m, t); b.append(w, p.m || `${p.d} ${p.y}`);
    b.onclick = () => { list.close(); open(i) }; return b;
  }));
}
$("#all").onclick = () => { vid.pause(); grid(); list.showModal() };
list.onclose = () => { if (want && shown) play() };

$("#copy").onclick = async () => {
  flush();
  const t = all.map(p => [p, set.get(p.id)]).filter(([, s]) => s.v).map(([p, s]) => `#${p.id.slice(1)} ${s.v === "want" ? "想要" : "不要"}，原片 ${r1(p.a + s.in)} 到 ${r1(p.a + s.out)} 秒${p.k === "360" ? `，方向 ${Math.round(s.yaw)}，仰角 ${Math.round(s.tilt)}，視角 ${Math.round(s.hfov)}` : ""}${s.open ? "，當開場" : ""}${s.before ? "，要看更前面" : ""}${s.after ? "，要看更後面" : ""}`).join("\n");
  if (!t) return say("還沒決定任何一段");
  try { await navigator.clipboard.writeText(t); say("已複製，貼到對話就可以") } catch { say("這個瀏覽器不能複製，請直接告訴 AI 助手你挑好了") }
};
addEventListener("pagehide", flush);
document.addEventListener("visibilitychange", () => { if (document.hidden) { flush(); vid.pause() } else if (want && shown && !list.open) play() });

// page.py serve 開的：選擇存回這台 Mac 的檔案
async function mac() {
  const r = await fetch("picks");
  if (!r.ok || !r.headers.get("content-type")?.includes("json")) return null;
  const rows = await r.json(); if (!Array.isArray(rows)) return null;
  return {
    collection: () => ({ limit: () => ({ get: async () => ({ docs: rows.map(x => ({ data: () => x })) }) }) }),
    doc: p => ({ set: async v => { const q = await fetch(p, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(v), keepalive: true }); if (!q.ok) throw new Error(q.status) } }),
  };
}
async function store() {
  try { db = await window.claude?.use?.("db") ?? null } catch { db = null }
  if (!db) try { db = await mac() } catch { db = null }
  if (db) try {
    const d = await db.collection("picks").limit(500).get();
    for (const x of d.docs) { const v = x.data(); if (set.has(v.id) && !touched.has(v.id)) Object.assign(set.get(v.id), v) }
    ready = true; for (const id of [...touched]) { touched.delete(id); put(id) } if (!pending) say("會自動儲存");
    if (shown) apply(); ui();
  } catch { db = null }
  ready = true; if (!db) say("暫存在這台裝置，挑完請按「複製結果」");
}
try {
  all = await (await fetch("data.json")).json();
  if (!all.length) throw new Error("沒有片段");
  for (const p of all) set.set(p.id, fresh(p));
  try { const q = JSON.parse(localStorage.getItem(KEY) || "null"); if (q) { for (const s of q.set) if (set.has(s.id)) { Object.assign(set.get(s.id), s); if (q.un) touched.add(s.id) } at = clamp(q.at || 0, 0, all.length - 1) } } catch { /* 略過壞掉的暫存 */ }
  loop(); open(at); store();
} catch (e) { $("#wait").textContent = "片段清單載入失敗，請重新整理"; console.error(e) }
