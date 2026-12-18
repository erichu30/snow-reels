// 在已開啟的頁面量測調色（只回傳統計數值，不下載檔案）。整段貼進 javascript_tool。
// 回傳 {kind, frames:[…]} 或 {error}；error 時改用截圖＋ style.py measure --crop
await (async () => {
  const big = (q) => [...document.querySelectorAll(q)].filter((e) => e.getBoundingClientRect().width > 150)
    .sort((a, b) => b.getBoundingClientRect().width * b.getBoundingClientRect().height - a.getBoundingClientRect().width * a.getBoundingClientRect().height)[0];
  const v = big('video'), el = v || big('img');
  if (!el) return { error: '找不到影片或圖片' };
  const W = 120, c = document.createElement('canvas');
  c.width = W; c.height = Math.round(W * (v ? v.videoHeight / v.videoWidth : el.naturalHeight / el.naturalWidth));
  const x = c.getContext('2d', { willReadFrequently: true });
  const px = () => { x.drawImage(el, 0, 0, c.width, c.height); const a = x.getImageData(0, 0, c.width, c.height).data, p = []; for (let i = 0; i < a.length; i += 4) p.push([a[i], a[i + 1], a[i + 2]]); return p; };
  const stat = (p) => {
    const q = p.map(([r, g, b]) => [0.2126 * r + 0.7152 * g + 0.0722 * b, r, g, b]).sort((m, n) => m[0] - n[0]), n = q.length;
    const mean = (s) => [1, 2, 3].map((j) => +(s.reduce((u, w) => u + w[j], 0) / Math.max(s.length, 1)).toFixed(1));
    const sat = (w) => { const M = Math.max(w[1], w[2], w[3]); return M ? (M - Math.min(w[1], w[2], w[3])) / M : 0; };
    const ms = (s) => (s.length > n * 0.03 ? +(s.reduce((u, w) => u + sat(w), 0) / s.length).toFixed(3) : null);
    const lit = q.filter((w) => w[0] > 25);
    return { y: [0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99].map((k) => Math.round(q[Math.floor(n * k)][0])),
      sh: mean(q.slice(0, n * 0.2)), mid: mean(q.slice(n * 0.4, n * 0.6)), hi: mean(q.slice(n * 0.85, n * 0.99)),
      sat: ms(q), warm: ms(lit.filter((w) => w[1] > w[3])), cool: ms(lit.filter((w) => w[3] > w[1])) };
  };
  try {
    if (!v) return { kind: 'image', frames: [stat(px())] };
    v.pause();
    const out = [], n = 16;
    for (let k = 0; k < n; k++) {
      const t = v.duration * (k + 0.5) / n;
      await new Promise((r) => { v.addEventListener('seeked', r, { once: true }); v.currentTime = t; setTimeout(r, 2500); });
      await new Promise((r) => setTimeout(r, 80));
      out.push({ t: +t.toFixed(2), ...stat(px()) });
    }
    return { kind: 'video', frames: out };
  } catch (e) { return { error: String(e) }; }
})()
