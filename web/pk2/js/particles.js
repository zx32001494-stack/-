(() => {
  const canvas = document.getElementById("particles");
  if (!canvas || !canvas.getContext) return;
  const ctx = canvas.getContext("2d");
  const reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  let w = 0, h = 0, dpr = 1, parts = [], raf = 0, last = 0;
  const mouse = { x: -9999, y: -9999 };

  function resize() {
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    w = window.innerWidth; h = window.innerHeight;
    canvas.width = Math.floor(w * dpr);
    canvas.height = Math.floor(h * dpr);
    canvas.style.width = w + "px";
    canvas.style.height = h + "px";
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const mobile = w < 700;
    const n = Math.round(Math.min(mobile ? 42 : 90, Math.max(28, (w * h) / (mobile ? 22000 : 18000))));
    parts = Array.from({ length: n }, () => spawn(true));
  }
  function spawn(anywhere) {
    const speed = 0.12 + Math.random() * 0.28;
    const ang = Math.random() * Math.PI * 2;
    return {
      x: anywhere ? Math.random() * w : Math.random() * w,
      y: anywhere ? Math.random() * h : h + 8,
      vx: Math.cos(ang) * speed,
      vy: Math.sin(ang) * speed - 0.05,
      r: 0.7 + Math.random() * 1.6,
      a: 0.25 + Math.random() * 0.55,
      hue: Math.random() < 0.72 ? 188 : 265
    };
  }
  function step(ts) {
    if (document.hidden) { raf = 0; return; }
    const dt = Math.min(32, ts - last || 16) / 16;
    last = ts;
    ctx.clearRect(0, 0, w, h);
    const link = w < 700 ? 78 : 118;
    for (const p of parts) {
      if (!reduce) {
        p.x += p.vx * dt;
        p.y += p.vy * dt;
        const dx = p.x - mouse.x, dy = p.y - mouse.y;
        const d2 = dx * dx + dy * dy;
        if (d2 < 140 * 140 && d2 > 1) {
          const d = Math.sqrt(d2);
          p.x += (dx / d) * 0.35 * dt;
          p.y += (dy / d) * 0.35 * dt;
        }
      }
      if (p.x < -10) p.x = w + 10;
      if (p.x > w + 10) p.x = -10;
      if (p.y < -10) p.y = h + 10;
      if (p.y > h + 10) p.y = -10;
    }
    for (let i = 0; i < parts.length; i++) {
      const a = parts[i];
      for (let j = i + 1; j < parts.length; j++) {
        const b = parts[j];
        const dx = a.x - b.x, dy = a.y - b.y;
        const d = Math.sqrt(dx * dx + dy * dy);
        if (d < link) {
          ctx.strokeStyle = "rgba(56,189,248," + ((1 - d / link) * 0.22).toFixed(3) + ")";
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(a.x, a.y);
          ctx.lineTo(b.x, b.y);
          ctx.stroke();
        }
      }
    }
    for (const p of parts) {
      ctx.beginPath();
      ctx.fillStyle = p.hue === 188 ? "rgba(103,232,249," + p.a.toFixed(2) + ")" : "rgba(167,139,250," + p.a.toFixed(2) + ")";
      ctx.shadowColor = p.hue === 188 ? "rgba(34,211,238,.8)" : "rgba(167,139,250,.7)";
      ctx.shadowBlur = 8;
      ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.shadowBlur = 0;
    if (!reduce) raf = requestAnimationFrame(step);
  }
  function start() {
    if (raf || reduce) { if (reduce) step(0); return; }
    last = 0;
    raf = requestAnimationFrame(step);
  }
  window.addEventListener("resize", () => { resize(); if (reduce) step(0); });
  window.addEventListener("pointermove", (e) => { mouse.x = e.clientX; mouse.y = e.clientY; }, { passive: true });
  window.addEventListener("pointerleave", () => { mouse.x = -9999; mouse.y = -9999; });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) start(); });
  resize();
  start();
  window.__pk2Particles = () => parts.length;
})();
