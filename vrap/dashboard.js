// Pembaruan otomatis. Semua teks dibuat dan di-escape di server; di sini hanya angka yang digambar.
"use strict";
(() => {
  const pill = document.getElementById("live"), figs = [...document.querySelectorAll("figure[data-key]")];
  const NS = "http://www.w3.org/2000/svg", H = 150, L = 34, B = 126, T = 10, SPAN = 300;
  const fmt = (v) => v.toLocaleString(document.documentElement.lang, { maximumFractionDigits: v < 10 ? 1 : 0 });
  let samples = [];

  // WCAG 2.2.2: yang bergerak sendiri harus bisa dijeda.
  let paused = false, ok = true;
  function label() {
    pill.classList.toggle("off", !ok && !paused);
    pill.classList.toggle("paused", paused);
    pill.lastElementChild.textContent = paused ? pill.dataset.paused : ok ? pill.dataset.on : pill.dataset.off;
  }
  function online(v) {
    ok = v;
    label();
  }
  function el(name, attrs, text) {
    const n = document.createElementNS(NS, name);
    for (const k in attrs) n.setAttribute(k, attrs[k]);
    if (text !== undefined) n.textContent = text;
    return n;
  }
  async function get(url) {
    const r = await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(8000) });
    if (r.redirected) location.reload(); // sesi berakhir
    if (!r.ok) throw new Error(r.status);
    return r;
  }

  // Bagian halaman yang berubah diganti di tempat, jadi posisi gulir dan kursor tidak hilang.
  async function refresh() {
    const next = new DOMParser().parseFromString(await (await get(location.pathname)).text(), "text/html");
    for (const old of document.querySelectorAll("[data-fresh]")) {
      const now = next.getElementById(old.id);
      if (now && now.innerHTML !== old.innerHTML && !old.contains(document.activeElement)) old.replaceWith(document.adoptNode(now));
    }
    document.title = next.title;
    bars();
  }

  function scale(max) {
    const unit = 10 ** Math.floor(Math.log10(max));
    return [1, 2, 5, 10].map((m) => m * unit).find((v) => v >= max);
  }
  function draw(fig) {
    const key = +fig.dataset.key, pts = samples.filter((s) => s[key] !== null);
    if (!pts.length) return;
    const end = samples[samples.length - 1][0], top = +fig.dataset.max || scale(Math.max(1, ...pts.map((s) => s[key])));
    const svg = fig.querySelector("svg"), W = svg.clientWidth || 420, parts = [];
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    const x = (t) => W - 6 - ((end - t) / SPAN) * (W - L - 6), y = (v) => B - (Math.min(v, top) / top) * (B - T);
    for (const v of [0, top / 2, top]) {
      parts.push(el("line", { class: "grid", x1: L, x2: W, y1: y(v), y2: y(v) }));
      parts.push(el("text", { x: L - 8, y: y(v) + 4, "text-anchor": "end" }, fmt(v)));
    }
    parts.push(el("text", { x: L, y: B + 18 }, fig.dataset.from), el("text", { x: W, y: B + 18, "text-anchor": "end" }, fig.dataset.to));
    const shown = pts.filter((s) => end - s[0] <= SPAN), d = shown.map((s) => `${x(s[0]).toFixed(1)} ${y(s[key]).toFixed(1)}`).join("L");
    parts.push(el("path", { class: "ar", d: `M${x(shown[0][0])} ${B}L${d}L${x(shown[shown.length - 1][0])} ${B}z` }), el("path", { class: "ln", d: `M${d}` }));
    // Tanpa kursor: nilai terbaru. Dengan kursor: nilai pada waktu yang ditunjuk.
    let at = shown[shown.length - 1];
    if (fig.pointer !== undefined) {
      at = shown.reduce((a, s) => (Math.abs(x(s[0]) - fig.pointer) < Math.abs(x(a[0]) - fig.pointer) ? s : a));
      parts.push(el("line", { class: "rule", x1: x(at[0]), x2: x(at[0]), y1: T, y2: B }));
    }
    parts.push(el("circle", { class: "dot", cx: x(at[0]), cy: y(at[key]), r: 5 }));
    svg.replaceChildren(...parts);
    fig.querySelector(".now").textContent = `${fmt(at[key])} ${fig.dataset.unit}`;
    fig.querySelector(".at").textContent = fig.pointer === undefined ? "" : new Date(at[0] * 1000).toLocaleTimeString(document.documentElement.lang);
  }
  async function live() {
    samples = await (await get("/live.json")).json();
    if (samples.length) document.getElementById("server").hidden = false;
    figs.forEach(draw);
  }
  for (const fig of figs) {
    const svg = fig.querySelector("svg");
    svg.addEventListener("pointermove", (e) => {
      const r = svg.getBoundingClientRect();
      fig.pointer = e.clientX - r.left;
      draw(fig);
    });
    svg.addEventListener("pointerleave", () => { delete fig.pointer; draw(fig); });
  }

  // Satu perhentian Tab per grafik; di dalamnya pindah dengan panah, Home, dan End. Tanpa skrip, tiap batang tetap bisa dicapai.
  function bars() {
    for (const svg of document.querySelectorAll("svg")) {
      const all = [...svg.querySelectorAll(".b[tabindex]")];
      if (all.length && !all.some((b) => b === document.activeElement)) all.forEach((b, i) => b.setAttribute("tabindex", i === all.length - 1 ? 0 : -1));
    }
  }
  document.addEventListener("keydown", (e) => {
    const now = document.activeElement.closest(".b[tabindex]");
    if (!now) return;
    const all = [...now.ownerSVGElement.querySelectorAll(".b[tabindex]")], i = all.indexOf(now);
    const to = { ArrowLeft: i - 1, ArrowRight: i + 1, Home: 0, End: all.length - 1 }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    if (!all[to]) return;
    now.setAttribute("tabindex", -1);
    all[to].setAttribute("tabindex", 0);
    all[to].focus();
  });
  bars();

  function every(ms, fn) {
    const run = async () => {
      if (!document.hidden && !paused) await fn().then(() => online(true), () => online(false));
      setTimeout(run, ms);
    };
    run();
  }
  // Sesi hampir habis: beri tahu lima menit sebelumnya, dan cukup satu tombol untuk memperpanjang.
  const ending = document.getElementById("ending");
  if (ending) {
    const arm = (left) => {
      ending.hidden = true;
      setTimeout(() => { ending.hidden = false; }, Math.max(0, (left - 300) * 1000));
    };
    ending.querySelector("button").addEventListener("click", async () => {
      const r = await fetch("/extend", { method: "POST", body: new URLSearchParams({ csrf: ending.dataset.csrf }) });
      if (r.ok && !r.redirected) arm((await r.json()).left); else location.reload();
    });
    arm(+ending.dataset.left);
  }
  if (!pill) return;
  pill.hidden = false;
  pill.addEventListener("click", () => { paused = !paused; label(); });
  online(true);
  if (figs.length) every(2000, live);
  setTimeout(() => every(15000, refresh), 15000);
})();
