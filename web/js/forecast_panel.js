/* 一号 · 5m / 15m 走势方向预判面板。纯代码规则（EMA20/EMA50、RSI14、ATR14、近期支撑压力），无 AI。
   浏览器直连 OKX 公共 K 线接口，每 30 秒自动刷新。只做展示，不影响交易引擎。 */
(() => {
  "use strict";
  const BASE = ["BTC-USDT-SWAP", "ETH-USDT-SWAP", "SOL-USDT-SWAP", "XRP-USDT-SWAP"];
  const REFRESH_MS = 30000;
  const st = { inst: "BTC-USDT-SWAP", mode: "both", data: {}, focus: [], held: [], busy: false, lastOk: 0, timer: null, seq: 0 };
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const short = (inst) => String(inst || "").replace("-USDT-SWAP", "").replace("-SWAP", "");
  const px = (x) => { if (x === null || x === undefined || !isFinite(x)) return "—"; const v = Number(x); const d = v >= 1000 ? 2 : v >= 100 ? 3 : v >= 10 ? 3 : v >= 1 ? 4 : v >= 0.01 ? 5 : 7; return v.toFixed(d); };
  const bjHM = (ms) => { const d = new Date(Number(ms) + 8 * 3600e3); const p = (n) => String(n).padStart(2, "0"); return p(d.getUTCHours()) + ":" + p(d.getUTCMinutes()); };
  const bjFull = (ms) => { const d = new Date(Number(ms) + 8 * 3600e3); const p = (n) => String(n).padStart(2, "0"); return d.getUTCFullYear() + "-" + p(d.getUTCMonth() + 1) + "-" + p(d.getUTCDate()) + " " + p(d.getUTCHours()) + ":" + p(d.getUTCMinutes()) + ":" + p(d.getUTCSeconds()); };

  function ema(vals, n) {
    const k = 2 / (n + 1), out = [];
    let e = null;
    for (let i = 0; i < vals.length; i++) {
      if (i < n - 1) { out.push(null); continue; }
      if (e === null) { let s = 0; for (let j = 0; j < n; j++) s += vals[j]; e = s / n; }
      else e = vals[i] * k + e * (1 - k);
      out.push(e);
    }
    return out;
  }
  function rsi(closes, n = 14) {
    if (closes.length < n + 1) return null;
    let g = 0, l = 0;
    for (let i = 1; i <= n; i++) { const d = closes[i] - closes[i - 1]; if (d >= 0) g += d; else l -= d; }
    g /= n; l /= n;
    for (let i = n + 1; i < closes.length; i++) { const d = closes[i] - closes[i - 1]; g = (g * (n - 1) + Math.max(d, 0)) / n; l = (l * (n - 1) + Math.max(-d, 0)) / n; }
    if (l === 0) return 100;
    return 100 - 100 / (1 + g / l);
  }
  function atr(bars, n = 14) {
    if (bars.length < n + 1) return null;
    const tr = [];
    for (let i = 1; i < bars.length; i++) { const b = bars[i], p = bars[i - 1]; tr.push(Math.max(b.h - b.l, Math.abs(b.h - p.c), Math.abs(b.l - p.c))); }
    let a = tr.slice(0, n).reduce((s, x) => s + x, 0) / n;
    for (let i = n; i < tr.length; i++) a = (a * (n - 1) + tr[i]) / n;
    return a;
  }

  function analyze(all, bar) {
    const closes = all.map((b) => b.c);
    const e20 = ema(closes, 20), e50 = ema(closes, 50);
    const r = rsi(closes, 14), a = atr(all, 14) || (all[all.length - 1].c * 0.003);
    const bars = all.slice(-42);
    const off = all.length - bars.length;
    const E20 = e20.slice(off), E50 = e50.slice(off);
    const last = bars[bars.length - 1], P = last.c;
    const ema20 = E20[E20.length - 1], ema50 = E50[E50.length - 1];
    const slope = E20[E20.length - 1] - E20[Math.max(0, E20.length - 4)];
    // 近期支撑 / 压力：最近 30 根（不含最新未收盘的极端插针影响较小）高低点，枢轴点优先
    const win = bars.slice(-30);
    let hi = -Infinity, lo = Infinity;
    win.forEach((b) => { hi = Math.max(hi, b.h); lo = Math.min(lo, b.l); });
    const pivH = [], pivL = [];
    for (let i = 2; i < win.length - 2; i++) {
      if (win[i].h >= win[i - 1].h && win[i].h >= win[i - 2].h && win[i].h >= win[i + 1].h && win[i].h >= win[i + 2].h) pivH.push(win[i].h);
      if (win[i].l <= win[i - 1].l && win[i].l <= win[i - 2].l && win[i].l <= win[i + 1].l && win[i].l <= win[i + 2].l) pivL.push(win[i].l);
    }
    let res = pivH.filter((x) => x > P + 0.15 * a).sort((x, y) => x - y)[0];
    if (res === undefined) res = hi > P + 0.15 * a ? hi : P + 1.0 * a;
    let sup = pivL.filter((x) => x < P - 0.15 * a).sort((x, y) => y - x)[0];
    if (sup === undefined) sup = lo < P - 0.15 * a ? lo : P - 1.0 * a;
    const upRes = pivH.filter((x) => x > res + 0.3 * a).sort((x, y) => x - y)[0] ?? (hi > res + 0.3 * a ? hi : res + 1.0 * a);
    const dnSup = pivL.filter((x) => x < sup - 0.3 * a).sort((x, y) => y - x)[0] ?? (lo < sup - 0.3 * a ? lo : sup - 1.0 * a);

    let score = 0;
    if (ema20 !== null && ema50 !== null) score += ema20 > ema50 ? 1 : -1;
    if (ema20 !== null) score += P > ema20 ? 1 : -1;
    score += slope > 0 ? 0.5 : slope < 0 ? -0.5 : 0;
    if (r !== null) score += r >= 55 ? 0.5 : r <= 45 ? -0.5 : 0;
    const bias = score >= 1.5 ? "bull" : score <= -1.5 ? "bear" : "range";
    const rsiTxt = r === null ? "—" : r.toFixed(1) + (r >= 70 ? "（超买）" : r <= 30 ? "（超卖）" : r >= 55 ? "（偏强）" : r <= 45 ? "（偏弱）" : "（中性）");

    const vols = bars.slice(-21, -1).map((b) => b.v);
    const vavg = vols.length ? vols.reduce((s, x) => s + x, 0) / vols.length : 0;
    const vr = vavg ? last.v / vavg : null;

    let dir, summary, main, weak, entry, sl, tp, side;
    if (bias === "bull") {
      side = "long";
      let pull = Math.max(sup, Math.min(ema20 ?? sup, P - 0.25 * a));
      if (pull >= P) pull = P - 0.3 * a;
      if (r !== null && r >= 70) {
        dir = "偏多 · 短线超买"; summary = "短线先回踩消化，守住再测上沿";
        main = { pts: [P, pull, pull + 0.15 * a, res], labels: ["主路径：先回踩 " + px(pull), "守住上测 " + px(res)] };
      } else {
        dir = "偏多 · 顺势"; summary = "均线多头排列，回踩不破顺势看压力";
        main = { pts: [P, pull, res, Math.max(upRes, res + 0.5 * a)], labels: ["主路径：回踩 " + px(pull) + " 顺势", "上测 " + px(res)] };
      }
      entry = pull; sl = sup - 0.35 * a; tp = res;
      if (tp - entry < 1.2 * (entry - sl)) tp = Math.max(upRes, res + 0.6 * a);
    } else if (bias === "bear") {
      side = "short";
      let bnc = Math.min(res, Math.max(ema20 ?? res, P + 0.25 * a));
      if (bnc <= P) bnc = P + 0.3 * a;
      if (r !== null && r <= 30) {
        dir = "偏空 · 短线超卖"; summary = "短线先反弹修复，受阻再测下沿";
        main = { pts: [P, bnc, bnc - 0.15 * a, sup], labels: ["主路径：先反弹 " + px(bnc), "受阻下测 " + px(sup)] };
      } else {
        dir = "偏空 · 顺势"; summary = "均线空头排列，反弹受阻顺势看支撑";
        main = { pts: [P, bnc, sup, Math.min(dnSup, sup - 0.5 * a)], labels: ["主路径：反弹 " + px(bnc) + " 顺势", "下测 " + px(sup)] };
      }
      entry = bnc; sl = res + 0.35 * a; tp = sup;
      if (entry - tp < 1.2 * (sl - entry)) tp = Math.min(dnSup, sup - 0.6 * a);
    } else {
      const mid = (sup + res) / 2;
      if (P >= mid) {
        side = "long"; dir = "震荡 · 区间偏上"; summary = "窄幅区间震荡，靠近上沿不追高，回踩下沿再看";
        main = { pts: [P, sup + 0.1 * a, res], labels: ["主路径：回踩支撑 " + px(sup), "区间上沿 " + px(res)] };
        entry = sup + 0.1 * a;
      } else {
        side = "long"; dir = "震荡 · 区间偏下"; summary = "窄幅区间震荡，靠近支撑观察企稳反弹";
        main = { pts: [P, P - 0.1 * a, sup + 0.1 * a, res], labels: ["主路径：支撑 " + px(sup) + " 企稳", "反弹看 " + px(res)] };
        entry = sup + 0.1 * a;
      }
      sl = sup - 0.35 * a; tp = res - 0.05 * a;
    }
    const brk = sup - 0.8 * a;
    weak = { pts: [P, P - 0.2 * a, sup, Math.min(dnSup, brk)], labels: ["转弱：跌破 " + px(sup) + " 看 " + px(Math.min(dnSup, brk))] };
    return { bar, bars, E20, E50, rsi: r, rsiTxt, atr: a, P, ema20, ema50, sup, res, bias, dir, summary, main, weak, entry, sl, tp, side, vr, score };
  }

  function drawChart(A, inst, W) {
    const H = 486, L = 74, R = 126, T = 46, B = 384;
    const plotR = W - R, futW = Math.max(190, (plotR - L) * 0.2), futL = plotR - futW;
    const bars = A.bars, n = bars.length;
    const step = (futL - L - 10) / n;
    const xOf = (i) => L + 10 + step * i + step / 2;
    let ymin = Infinity, ymax = -Infinity;
    bars.forEach((b) => { ymin = Math.min(ymin, b.l); ymax = Math.max(ymax, b.h); });
    [A.sup, A.res, A.sl, A.tp, A.entry].concat(A.main.pts, A.weak.pts).forEach((v) => { if (isFinite(v)) { ymin = Math.min(ymin, v); ymax = Math.max(ymax, v); } });
    const pad = (ymax - ymin) * 0.08 || 1; ymin -= pad; ymax += pad;
    const yOf = (v) => B - ((v - ymin) / (ymax - ymin)) * (B - T);
    const tfName = A.bar === "5m" ? "5分钟" : "15分钟";
    const uid = "fc_" + A.bar + "_" + Math.round(W);
    const s = [];
    s.push('<svg viewBox="0 0 ' + W + ' ' + H + '" width="100%" xmlns="http://www.w3.org/2000/svg" class="fc-svg" role="img" aria-label="' + esc(short(inst)) + ' ' + tfName + '方向预判">');
    s.push('<defs><marker id="' + uid + 'G" markerWidth="10" markerHeight="10" refX="7" refY="3" orient="auto"><path d="M0,0 L0,6 L8,3 z" fill="#22c55e"/></marker><marker id="' + uid + 'R" markerWidth="10" markerHeight="10" refX="7" refY="3" orient="auto"><path d="M0,0 L0,6 L8,3 z" fill="#f87171"/></marker></defs>');
    s.push('<rect x="0" y="0" width="' + W + '" height="' + H + '" rx="4" fill="#0e1116" stroke="#2b3139"/>');
    s.push('<text x="' + L + '" y="29" fill="#f8fafc" font-size="16" font-weight="700">' + esc(short(inst)) + ' ' + tfName + ' K线方向预判</text>');
    s.push('<text x="' + (L + 250) + '" y="29" fill="#94a3b8" font-size="13">' + esc(A.summary) + ' · RSI14 ' + (A.rsi === null ? "—" : A.rsi.toFixed(1)) + '</text>');
    for (let k = 0; k <= 4; k++) {
      const v = ymin + ((ymax - ymin) * k) / 4, y = yOf(v);
      s.push('<line x1="' + L + '" y1="' + y.toFixed(1) + '" x2="' + plotR + '" y2="' + y.toFixed(1) + '" stroke="#1f2937"/>');
      s.push('<text x="' + (L - 8) + '" y="' + (y + 4).toFixed(1) + '" fill="#64748b" font-size="11" text-anchor="end">' + px(v) + '</text>');
    }
    s.push('<rect x="' + futL.toFixed(1) + '" y="' + T + '" width="' + futW.toFixed(1) + '" height="' + (B - T) + '" fill="#1e293b" opacity="0.45"/>');
    s.push('<line x1="' + futL.toFixed(1) + '" y1="' + T + '" x2="' + futL.toFixed(1) + '" y2="' + B + '" stroke="#475569" stroke-dasharray="4,4"/>');
    s.push('<text x="' + (futL + 10).toFixed(1) + '" y="' + (T + 18) + '" fill="#94a3b8" font-size="11" font-weight="600">未来方向推演区</text>');
    // 支撑 / 压力带
    const band = Math.max(0.12 * A.atr, (ymax - ymin) * 0.004);
    const yR1 = yOf(A.res + band), yR2 = yOf(A.res - band), yS1 = yOf(A.sup + band), yS2 = yOf(A.sup - band);
    s.push('<rect x="' + L + '" y="' + yR1.toFixed(1) + '" width="' + (plotR - L) + '" height="' + Math.max(2, yR2 - yR1).toFixed(1) + '" fill="#ef4444" opacity="0.13"/>');
    s.push('<rect x="' + L + '" y="' + yS1.toFixed(1) + '" width="' + (plotR - L) + '" height="' + Math.max(2, yS2 - yS1).toFixed(1) + '" fill="#22c55e" opacity="0.13"/>');
    s.push('<line x1="' + L + '" y1="' + yOf(A.res).toFixed(1) + '" x2="' + plotR + '" y2="' + yOf(A.res).toFixed(1) + '" stroke="#ef4444" stroke-dasharray="6,4" opacity="0.75"/>');
    s.push('<line x1="' + L + '" y1="' + yOf(A.sup).toFixed(1) + '" x2="' + plotR + '" y2="' + yOf(A.sup).toFixed(1) + '" stroke="#22c55e" stroke-dasharray="6,4" opacity="0.75"/>');
    // 蜡烛
    const bw = Math.max(3, step * 0.62);
    bars.forEach((b, i) => {
      const x = xOf(i), up = b.c >= b.o, col = up ? "#22c55e" : "#ef4444";
      const yo = yOf(b.o), yc = yOf(b.c);
      s.push('<line x1="' + x.toFixed(1) + '" y1="' + yOf(b.h).toFixed(1) + '" x2="' + x.toFixed(1) + '" y2="' + yOf(b.l).toFixed(1) + '" stroke="' + col + '" stroke-width="1.3"' + (b.confirm ? "" : ' opacity="0.75"') + '/>');
      s.push('<rect x="' + (x - bw / 2).toFixed(1) + '" y="' + Math.min(yo, yc).toFixed(1) + '" width="' + bw.toFixed(1) + '" height="' + Math.max(1, Math.abs(yc - yo)).toFixed(1) + '" fill="' + col + '" rx="1"' + (b.confirm ? "" : ' opacity="0.75"') + '/>');
    });
    // 均线
    const line = (arr, col) => { let d = ""; arr.forEach((v, i) => { if (v === null || v === undefined) return; d += (d ? " L" : "M") + xOf(i).toFixed(1) + "," + yOf(v).toFixed(1); }); return d ? '<path d="' + d + '" fill="none" stroke="' + col + '" stroke-width="1.6" opacity="0.9"/>' : ""; };
    s.push(line(A.E20, "#f0b90b"));
    s.push(line(A.E50, "#a78bfa"));
    // 时间轴（北京时间）
    const every = Math.max(1, Math.round(n / 6));
    for (let i = 0; i < n; i += every) s.push('<text x="' + xOf(i).toFixed(1) + '" y="' + (B + 24) + '" fill="#64748b" font-size="11" text-anchor="middle">' + bjHM(bars[i].t) + '</text>');
    s.push('<text x="' + (futL + futW / 2).toFixed(1) + '" y="' + (B + 24) + '" fill="#64748b" font-size="11" text-anchor="middle">未来推演</text>');
    // 未来路径
    const x0 = xOf(n - 1);
    const fx = (j, m) => futL + 8 + ((futW - 22) * j) / (m - 1);
    const path = (P, col, mk) => { const m = P.pts.length; let d = ""; P.pts.forEach((v, j) => { d += (j ? " L" : "M") + (j ? fx(j, m) : x0).toFixed(1) + "," + yOf(v).toFixed(1); }); return '<path d="' + d + '" fill="none" stroke="' + col + '" stroke-width="2.2" stroke-dasharray="7,5" marker-end="url(#' + uid + mk + ')"/>'; };
    s.push(path(A.main, "#22c55e", "G"));
    s.push(path(A.weak, "#f87171", "R"));
    // 未来区标签：统一放在推演区底部的说明块里，避免和路径、价位线互相遮挡
    const bx = L, bw2 = plotR - L, by = B + 34;
    s.push('<rect x="' + bx.toFixed(1) + '" y="' + by.toFixed(1) + '" width="' + bw2.toFixed(1) + '" height="60" rx="3" fill="#0b0f17" opacity="0.82" stroke="#2b3139"/>');

    const fs = W < 900 ? 12 : 13;
    const c1 = bx + 10, c2 = bx + (bw2) * 0.36, c3 = bx + (bw2) * 0.68;
    s.push('<text x="' + c1.toFixed(1) + '" y="' + (by + 24).toFixed(1) + '" fill="#4ade80" font-size="' + fs + '" font-weight="700">' + esc(A.main.labels[0]) + '</text>');
    s.push('<text x="' + c1.toFixed(1) + '" y="' + (by + 46).toFixed(1) + '" fill="#4ade80" font-size="' + fs + '" font-weight="700">' + esc(A.main.labels[1]) + '</text>');
    s.push('<text x="' + c2.toFixed(1) + '" y="' + (by + 24).toFixed(1) + '" fill="#fca5a5" font-size="' + fs + '" font-weight="600">' + esc(A.weak.labels[0]) + '</text>');
    s.push('<text x="' + c2.toFixed(1) + '" y="' + (by + 46).toFixed(1) + '" fill="#94a3b8" font-size="' + (fs - 1) + '">' + (A.side === "long" ? "做多参考" : "做空参考") + ' · 纯代码推演，非开仓指令</text>');
    s.push('<text x="' + c3.toFixed(1) + '" y="' + (by + 36).toFixed(1) + '" font-size="' + (fs + 0.5) + '" font-weight="700"><tspan fill="#f0b90b">参考进场 ' + px(A.entry) + '</tspan><tspan fill="#fb7185" dx="14">止损 ' + px(A.sl) + '</tspan><tspan fill="#34d399" dx="14">止盈 ' + px(A.tp) + '</tspan></text>');
    // 参考进场 / 止损 / 止盈：只在推演区画短虚线，并在线左端用小色块短标签
    const lv = (v, col, txt) => { const y = yOf(v); return '<line x1="' + futL.toFixed(1) + '" y1="' + y.toFixed(1) + '" x2="' + plotR + '" y2="' + y.toFixed(1) + '" stroke="' + col + '" stroke-width="1.3" stroke-dasharray="2,3"/><rect x="' + (futL - 30).toFixed(1) + '" y="' + (y - 8).toFixed(1) + '" width="28" height="16" rx="2" fill="' + col + '"/><text x="' + (futL - 16).toFixed(1) + '" y="' + (y + 4).toFixed(1) + '" fill="#0b0f17" font-size="10.5" font-weight="700" text-anchor="middle">' + txt + '</text>'; };
    s.push(lv(A.entry, "#f0b90b", "进场"));
    s.push(lv(A.sl, "#fb7185", "止损"));
    s.push(lv(A.tp, "#34d399", "止盈"));
    // 右侧价格标签
    const rx = plotR + R / 2;
    const tag = (v, fill, bg, txt) => { const y = yOf(v); return '<rect x="' + (plotR + 6) + '" y="' + (y - 11).toFixed(1) + '" width="' + (R - 12) + '" height="22" rx="3" fill="' + bg + '"/><text x="' + rx.toFixed(1) + '" y="' + (y + 4).toFixed(1) + '" fill="' + fill + '" font-size="11.5" font-weight="700" text-anchor="middle">' + txt + " " + px(v) + '</text>'; };
    const tags = [[A.res, "#fecaca", "#3b1d24", "压力"], [A.P, "#ffffff", "#334155", "现价"], [A.sup, "#bbf7d0", "#14301f", "支撑"]].map((t) => ({ t, y: yOf(t[0]) })).sort((a, b) => a.y - b.y);
    for (let i = 1; i < tags.length; i++) if (tags[i].y - tags[i - 1].y < 24) tags[i].y = tags[i - 1].y + 24;
    if (tags[tags.length - 1].y > B - 11) { const d = tags[tags.length - 1].y - (B - 11); tags.forEach((t) => { t.y -= d; }); }
    tags.forEach(({ t, y }) => s.push('<rect x="' + (plotR + 6) + '" y="' + (y - 11).toFixed(1) + '" width="' + (R - 12) + '" height="22" rx="3" fill="' + t[2] + '"/><text x="' + rx.toFixed(1) + '" y="' + (y + 4).toFixed(1) + '" fill="' + t[1] + '" font-size="11.5" font-weight="700" text-anchor="middle">' + t[3] + " " + px(t[0]) + '</text>'));
    s.push('</svg>');
    return s.join("");
  }

  function infoBox(A) {
    const sideTxt = A.side === "long" ? "做多参考" : "做空参考";
    const rr = Math.abs(A.tp - A.entry) / Math.max(1e-12, Math.abs(A.entry - A.sl));
    const fee = 0.0004 * A.entry; // 双边 0.02% 估算
    const net = Math.abs(A.tp - A.entry) - fee;
    return '<div class="fc-info">' +
      '<div class="fc-kv"><span>方向判断</span><b class="' + (A.bias === "bull" ? "up" : A.bias === "bear" ? "dn" : "rg") + '">' + esc(A.dir) + '</b></div>' +
      '<div class="fc-kv"><span>RSI14</span><b>' + esc(A.rsiTxt) + '</b></div>' +
      '<div class="fc-kv"><span>EMA20 / EMA50</span><b>' + px(A.ema20) + ' / ' + px(A.ema50) + '</b></div>' +
      '<div class="fc-kv"><span>支撑 / 压力</span><b><i class="up">' + px(A.sup) + '</i> / <i class="dn">' + px(A.res) + '</i></b></div>' +
      '<div class="fc-kv"><span>量比（最新/前20均量）</span><b>' + (A.vr === null ? "—" : A.vr.toFixed(2) + (A.vr >= 1.5 ? " 放量" : A.vr < 0.7 ? " 缩量" : "")) + '</b></div>' +
      '<div class="fc-kv"><span>' + sideTxt + ' 进场</span><b class="am">' + px(A.entry) + '</b></div>' +
      '<div class="fc-kv"><span>止损 / 止盈</span><b><i class="dn">' + px(A.sl) + '</i> / <i class="up">' + px(A.tp) + '</i></b></div>' +
      '<div class="fc-kv"><span>盈亏比 / 扣费后空间</span><b>' + rr.toFixed(2) + ' / ' + (net > 0 ? "+" : "") + (net / A.entry * 100).toFixed(2) + '%</b></div>' +
      '</div>';
  }

  async function fetchBars(inst, bar) {
    const url = "https://www.okx.com/api/v5/market/candles?instId=" + encodeURIComponent(inst) + "&bar=" + bar + "&limit=120";
    const ctl = new AbortController(); const to = setTimeout(() => ctl.abort(), 12000);
    try {
      const r = await fetch(url, { cache: "no-store", signal: ctl.signal });
      if (!r.ok) throw new Error("HTTP " + r.status);
      const j = await r.json();
      if (String(j.code) !== "0" || !Array.isArray(j.data) || j.data.length < 55) throw new Error("数据不足");
      return j.data.map((k) => ({ t: +k[0], o: +k[1], h: +k[2], l: +k[3], c: +k[4], v: +k[5], confirm: k[8] === "1" })).reverse();
    } finally { clearTimeout(to); }
  }

  async function loadFocus() {
    try {
      const cfg = window.OKX_BOARD || {};
      const url = (cfg.snapshotURL || "data/snapshot.json") + "?t=" + Date.now();
      const r = await fetch(url, { cache: "no-store" });
      if (!r.ok) return;
      const s = await r.json();
      const c = s.challenge100 || s;
      const a = c.arena || {};
      st.held = (c.openPositions || []).map((p) => p.instId).filter(Boolean);
      st.focus = (a.focus || []).filter(Boolean);
      renderSyms();
    } catch (e) { /* 焦点池读不到时仍保留默认四个主流币 */ }
  }

  function renderSyms() {
    const box = $("fc-syms"); if (!box) return;
    const list = BASE.slice();
    st.held.concat(st.focus).forEach((x) => { if (!list.includes(x)) list.push(x); });
    if (!list.includes(st.inst)) list.push(st.inst);
    box.innerHTML = list.map((x) => '<button type="button" class="btn' + (x === st.inst ? " on" : "") + '" data-inst="' + esc(x) + '">' + esc(short(x)) + (st.held.includes(x) ? '<i class="fc-held">持</i>' : "") + '</button>').join("");
  }

  function render() {
    const body = $("fc-body"); if (!body) return;
    const tfs = st.mode === "both" ? ["5m", "15m"] : [st.mode];
    const W = st.mode === "both" ? 760 : 1220;
    const html = tfs.map((tf) => {
      const d = st.data[st.inst + "|" + tf];
      if (!d || !d.A) return '<div class="fc-cell"><div class="fc-empty">' + (d && d.err ? esc(d.err) : "正在读取 OKX 公共 K 线…") + '</div></div>';
      return '<div class="fc-cell">' + drawChart(d.A, st.inst, W) + infoBox(d.A) + (d.stale ? '<div class="fc-warn">本次刷新失败，显示的是 ' + bjHM(d.at) + ' 的数据</div>' : "") + '</div>';
    }).join("");
    body.className = "fc-body" + (st.mode === "both" ? " two" : "");
    body.innerHTML = html;
  }

  function setStatus(txt, bad) { const el = $("fc-status"); if (el) { el.textContent = txt; el.className = "sub fc-status" + (bad ? " bad" : ""); } }

  async function refresh() {
    if (st.busy) return;
    st.busy = true;
    const my = ++st.seq, inst = st.inst;
    const btn = $("fc-refresh"); if (btn) btn.disabled = true;
    const tfs = ["5m", "15m"];
    const res = await Promise.allSettled(tfs.map((tf) => fetchBars(inst, tf)));
    if (my === st.seq && inst === st.inst) {
      let ok = 0, fail = 0;
      res.forEach((r, i) => {
        const key = inst + "|" + tfs[i];
        if (r.status === "fulfilled") { try { st.data[key] = { A: analyze(r.value, tfs[i]), at: Date.now(), stale: false }; ok++; } catch (e) { fail++; if (st.data[key]) st.data[key].stale = true; else st.data[key] = { err: "K 线数据解析失败" }; } }
        else { fail++; if (st.data[key] && st.data[key].A) st.data[key].stale = true; else st.data[key] = { err: "暂时无法读取 OKX 公共 K 线（网络或跨域受限），30 秒后自动重试" }; }
      });
      if (ok) st.lastOk = Date.now();
      render();
      if (!fail) setStatus("OKX 实时数据 · 更新于 " + bjFull(Date.now()) + " 北京时间 · 每 30 秒自动刷新", false);
      else if (ok || st.lastOk) setStatus("部分 K 线刷新失败，保留上次数据 · 上次成功 " + bjFull(st.lastOk) + " 北京时间", true);
      else setStatus("OKX 公共 K 线暂时读取失败，30 秒后自动重试", true);
    }
    st.busy = false;
    if (btn) btn.disabled = false;
    if (inst !== st.inst) refresh();
  }

  function build() {
    const anchor = $("news-panel");
    if (!anchor || $("fc-panel")) return false;
    const sec = document.createElement("section");
    sec.className = "card fc"; sec.id = "fc-panel";
    sec.innerHTML =
      '<div class="fc-head">' +
        '<h2>5m / 15m 走势方向预判</h2>' +
        '<span class="sub">纯代码规则推演 · EMA20/EMA50 · RSI14 · 支撑压力 · 无 AI · 仅供参考，不构成开仓指令</span>' +
        '<span class="sub fc-status" id="fc-status">连接 OKX 公共行情…</span>' +
      '</div>' +
      '<div class="fc-ctl">' +
        '<div class="fc-grp" id="fc-syms"></div>' +
        '<div class="fc-grp" id="fc-modes"><button type="button" class="btn on" data-mode="both">5m + 15m 并排</button><button type="button" class="btn" data-mode="5m">只看 5m</button><button type="button" class="btn" data-mode="15m">只看 15m</button></div>' +
        '<button type="button" class="btn fc-rf" id="fc-refresh">手动刷新</button>' +
        '<span class="fc-legend"><i class="g"></i>绿虚线=主路径<i class="r"></i>红虚线=跌破转弱<i class="e2"></i>EMA20<i class="e5"></i>EMA50</span>' +
      '</div>' +
      '<div class="fc-body two" id="fc-body"></div>';
    anchor.parentNode.insertBefore(sec, anchor.nextSibling);
    $("fc-syms").addEventListener("click", (e) => { const b = e.target.closest("button[data-inst]"); if (!b) return; st.inst = b.dataset.inst; renderSyms(); render(); refresh(); });
    $("fc-modes").addEventListener("click", (e) => { const b = e.target.closest("button[data-mode]"); if (!b) return; st.mode = b.dataset.mode; [...$("fc-modes").children].forEach((x) => x.classList.toggle("on", x === b)); render(); });
    $("fc-refresh").addEventListener("click", () => { loadFocus(); refresh(); });
    renderSyms(); render();
    return true;
  }

  function start() {
    if (!build()) return;
    loadFocus(); refresh();
    st.timer = setInterval(() => { if (!document.hidden) refresh(); }, REFRESH_MS);
    setInterval(loadFocus, 60000);
    window.addEventListener("resize", () => render());
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
  window.Bot1Forecast = { state: st, refresh };
})();
