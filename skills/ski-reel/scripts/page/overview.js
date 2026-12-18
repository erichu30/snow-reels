// 總覽頁：預設來自 data.json 的 v，使用者改的存回這台 Mac（page.py 的伺服器）
const $ = q => document.querySelector(q), el = (t, p = {}, ...k) => { const e = Object.assign(document.createElement(t), p); e.append(...k); return e };
const KEY = "ski-all:" + document.documentElement.dataset.page, mine = new Map(), unsent = new Map(), cards = new Map(), STEP = 60;
let all = [], list = [], drawn = 0, tab = "want", at = 0;
const v = p => mine.get(p.id) ?? p.v, reason = p => p.why.split("：")[0];

const say = (t, bad) => { $("#state").textContent = t; $("#state").classList.toggle("bad", !!bad) };
const keep = () => { try { localStorage.setItem(KEY, JSON.stringify([...unsent])) } catch { /* 沒有本機儲存也能用 */ } };
let busy = false;
async function send() {
  if (busy) return; busy = true;
  while (unsent.size) {
    const [id, x] = unsent.entries().next().value; say("儲存中");
    try {
      const r = await fetch("picks/" + id, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id, v: x, in: 0, out: all.find(p => p.id === id).dur }), keepalive: true });
      if (!r.ok) throw new Error(r.status);
      if (unsent.get(id) === x) unsent.delete(id);
      keep();
    } catch { busy = false; say("沒存成功，會自動再試", true); setTimeout(send, 4000); return }
  }
  busy = false; say("已儲存");
}
function mark(p, x) { if (v(p) === x) return; mine.set(p.id, x); unsent.delete(p.id); unsent.set(p.id, x); keep(); paint(p); tabs(); send() }

// 畫面內的才載入播放，離開就釋放；伺服器不支援分段讀取，所以整支抓下來再播
const still = matchMedia("(prefers-reduced-motion: reduce)");
const eye = new IntersectionObserver(es => es.forEach(e => {
  const b = e.target;
  if (!e.isIntersecting || $("#box").open) return stop(b);
  if (b.vid || still.matches) return;
  const w = b.vid = el("video", { muted: true, loop: true, playsInline: true });
  fetch(`v/${b.p.id}.mp4`).then(r => r.ok ? r.blob() : Promise.reject(r.status)).then(x => { if (b.vid !== w) return; w.src = URL.createObjectURL(new Blob([x], { type: "video/mp4" })); w.onplaying = () => { if (b.vid === w && !w.isConnected) b.querySelector("img").after(w) }; return w.play() }).catch(() => {});
}), { threshold: .6 });
function stop(b) { const w = b.vid; if (!w) return; b.vid = null; w.pause(); if (w.src) URL.revokeObjectURL(w.src); w.remove() }
function look() { for (const { see } of cards.values()) { eye.unobserve(see); eye.observe(see) } }

function paint(p) {
  const c = cards.get(p.id), x = v(p);
  if (c) {
    c.box.className = "c " + x; c.n.setAttribute("aria-pressed", x === "no"); c.y.setAttribute("aria-pressed", x === "want");
    c.t.replaceChildren(el("i", { textContent: `${p.d || "日期不明"} ${p.y}` }), el("br"), mine.has(p.id) && x !== p.v ? "你改的" : x === "no" ? p.why : "建議要");
  }
  if ($("#box").open && list[at] === p) show();
}
function card(p) {
  const see = el("button", { className: "see", p, onclick: () => open(list.indexOf(p)) }, el("img", { src: `t/${p.id}.jpg`, alt: "", loading: "lazy" }), el("b", { textContent: p.k }));
  see.setAttribute("aria-label", `放大看 ${p.d} ${p.y}`);
  const n = el("button", { className: "n", textContent: "不要", onclick: () => mark(p, "no") }), y = el("button", { className: "y", textContent: "要", onclick: () => mark(p, "want") }), t = el("small");
  const box = el("div", {}, see, el("div", { className: "two" }, n, y), t);
  cards.set(p.id, { box, see, n, y, t }); paint(p); eye.observe(see);
  return box;
}
function more() { const a = list.slice(drawn, drawn + STEP); drawn += a.length; $("#grid").append(...a.map(card)) }
function tabs() {
  const w = all.filter(p => v(p) === "want").length, T = { want: `要 ${w}`, no: `不要 ${all.length - w}`, all: `全部 ${all.length}` };
  $("#tabs").replaceChildren(...Object.entries(T).map(([k, t]) => { const b = el("button", { textContent: t, onclick: () => { tab = k; draw() } }); b.setAttribute("aria-pressed", tab === k); return b }));
}
function draw() {
  for (const { see } of cards.values()) { eye.unobserve(see); stop(see) }
  cards.clear(); tabs(); $("#why").hidden = tab === "want";
  const k = $("#kind").value, w = tab === "want" ? "" : $("#why").value;
  list = all.filter(p => (tab === "all" || v(p) === tab) && (!k || p.k === k || p.y === k) && (!w || reason(p) === w));
  if ($("#sort").value) list = [...list].sort((a, b) => a.d < b.d ? -1 : a.d > b.d ? 1 : 0);
  drawn = 0; $("#grid").replaceChildren(); scrollTo(0, 0);
  if (list.length) more(); else $("#grid").append(el("p", { id: "none", textContent: "這裡沒有片段" }));
}
new IntersectionObserver(e => { if (e[0].isIntersecting && drawn < list.length) more() }, { rootMargin: "900px" }).observe($("#end"));

function show() {
  const p = list[at], x = v(p);
  $("#name").textContent = `${at + 1}/${list.length}　${p.k}　${p.d || "日期不明"}　${p.y}　#${p.id.slice(1)}`;
  $("#reason").textContent = p.why ? `建議不要：${p.why}` : "建議要";
  $("#bn").setAttribute("aria-pressed", x === "no"); $("#by").setAttribute("aria-pressed", x === "want");
  $("#prev").disabled = !at; $("#next").disabled = at === list.length - 1;
}
let url, turn = 0;
async function open(i) {
  at = Math.min(list.length - 1, Math.max(0, i)); const my = ++turn, b = $("#big"), p = list[at];
  if (!$("#box").open) { $("#box").showModal(); for (const { see } of cards.values()) stop(see) }
  show(); b.poster = `t/${p.id}.jpg`; b.removeAttribute("src"); b.load();
  try {
    const x = await (await fetch(`v/${p.id}.mp4`)).blob(); if (my !== turn) return;
    if (url) URL.revokeObjectURL(url);
    b.src = url = URL.createObjectURL(new Blob([x], { type: "video/mp4" })); await b.play();
  } catch { /* 播不了就看縮圖，點一下可以再播 */ }
}
const choose = x => { mark(list[at], x); if (at < list.length - 1) open(at + 1) };
$("#bn").onclick = () => choose("no"); $("#by").onclick = () => choose("want");
$("#prev").onclick = () => open(at - 1); $("#next").onclick = () => open(at + 1);
$("#big").onclick = e => e.target.paused ? e.target.play() : e.target.pause();
$("#close").onclick = () => $("#box").close();
$("#box").onclose = () => { turn++; $("#big").pause(); while (drawn <= at && drawn < list.length) more(); cards.get(list[at].id)?.box.scrollIntoView({ block: "center" }); look() };
$("#box").onkeydown = e => { const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (d && list[at + d]) { e.preventDefault(); open(at + d) } };

const options = (q, first, xs) => $(q).replaceChildren(el("option", { value: "", textContent: first }), ...xs.map(([x, n]) => el("option", { value: x, textContent: `${x} ${n}` })));
const count = f => { const m = new Map(); for (const p of all) { const x = f(p); if (x) m.set(x, (m.get(x) || 0) + 1) } return [...m].sort((a, b) => b[1] - a[1]) };
try {
  all = await (await fetch("data.json")).json();
  const r = await fetch("picks"); if (!r.ok) throw new Error(r.status);
  const ids = new Set(all.map(p => p.id)), put = (id, x) => { if (ids.has(id) && (x === "want" || x === "no")) mine.set(id, x) };
  for (const x of await r.json()) put(x.id, x.v);
  try { for (const [id, x] of JSON.parse(localStorage.getItem(KEY) || "[]")) if (ids.has(id)) { put(id, x); unsent.set(id, x) } } catch { /* 略過壞掉的暫存 */ }
  options("#kind", "全部種類", [...count(p => p.k), ...count(p => p.y)]); options("#why", "全部原因", count(reason));
  for (const q of ["#kind", "#why", "#sort"]) $(q).onchange = draw;
  draw(); if (unsent.size) send(); else say("會自動儲存");
} catch (e) { say("片段載入失敗，請重新整理", true); console.error(e) }
