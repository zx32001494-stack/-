/* 八号 · 市场观察台实时因子面板（独立脚本，不影响原看板逻辑） */
(function () {
  "use strict";
  var root = document.getElementById("marketObs");
  if (!root) return;
  var LOCAL = location.hostname === "127.0.0.1" || location.hostname === "localhost";
  var RAW = "https://raw.githubusercontent.com/zx32001494-stack/-/refs/heads/pk8/";
  var obs = null, snapObs = null, lastSig = "", lastLoad = 0, loadErr = "";

  function isNum(v) { return typeof v === "number" && isFinite(v); }
  function n(v) { if (v === null || v === undefined || v === "" || typeof v === "boolean") return null; var x = Number(v); return isFinite(x) ? x : null; }
  function get(o, path) { var p = path.split("."), c = o; for (var i = 0; i < p.length; i++) { if (c === null || c === undefined) return null; c = c[p[i]]; } return c === undefined ? null : c; }
  function esc(s) { return String(s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function fx(v, d, sign) { v = n(v); if (v === null) return "-"; var s = v.toFixed(d === undefined ? 2 : d); if (sign && v > 0) s = "+" + s; return s; }
  function pctS(v, d) { var s = fx(v, d === undefined ? 2 : d, true); return s === "-" ? "-" : s + "%"; }
  function usd(v) { v = n(v); if (v === null) return "-"; var a = Math.abs(v), s = v < 0 ? "-" : ""; if (a >= 1e8) return s + (a / 1e8).toFixed(2) + "亿"; if (a >= 1e4) return s + (a / 1e4).toFixed(a >= 1e6 ? 0 : 1) + "万"; return s + a.toFixed(0); }
  function cls(v) { v = n(v); return v === null || v === 0 ? "" : v > 0 ? "up" : "dn"; }
  function bjNow() { return new Date().toLocaleTimeString("zh-CN", { hour12: false, timeZone: "Asia/Shanghai" }); }
  function hhmm(t) { return typeof t === "string" && t.length >= 16 ? t.slice(5, 16) : "-"; }

  function fetchJSON(u) {
    return fetch(u + (u.indexOf("?") >= 0 ? "&" : "?") + "_=" + Date.now(), { cache: "no-store" }).then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); });
  }

  // ---------- 数据加载 ----------
  function load() {
    var jobs = [];
    if (LOCAL) jobs.push(fetchJSON("market-observation.json"));
    else { jobs.push(fetchJSON(RAW + "data/market-observation.json")); }
    jobs.push(fetchJSON(LOCAL ? "/api/snapshot" : RAW + "data/snapshot.json").then(function (s) { return s && s.marketObservation ? s.marketObservation : null; }).catch(function () { return null; }));
    return Promise.all([jobs[0].catch(function (e) { return { __err: String(e && e.message || e) }; }), jobs[1]]).then(function (res) {
      var file = res[0] && !res[0].__err ? res[0] : null;
      snapObs = res[1] || null;
      var pick = null;
      [file, snapObs].forEach(function (o) { if (o && o.generatedAt && (!pick || String(o.generatedAt) > String(pick.generatedAt))) pick = o; });
      if (pick) { obs = pick; loadErr = ""; } else { loadErr = (res[0] && res[0].__err) || "无数据"; }
      lastLoad = Date.now();
      render();
    });
  }

  // ---------- 小组件 ----------
  function kpi(label, value, sub, c) {
    return '<div class="mo-kpi"><div class="mo-k">' + label + '</div><div class="mo-v mono ' + (c || "") + '">' + value + '</div><div class="mo-s">' + (sub || "") + '</div></div>';
  }
  function row(k, v, c) { return '<div class="mo-row"><span>' + k + '</span><b class="mono ' + (c || "") + '">' + v + '</b></div>'; }
  function card(title, body, extra) { return '<article class="mo-card"><div class="mo-card-h"><b>' + title + '</b>' + (extra ? '<span class="mono">' + extra + '</span>' : "") + '</div>' + body + '</article>'; }
  function chartBox(title, sub, id, legend) {
    return '<article class="mo-card mo-chart"><div class="mo-card-h"><b>' + title + '</b><span class="mono">' + (sub || "") + '</span></div>' + (legend ? '<div class="mo-legend">' + legend + '</div>' : "") + '<div class="mo-svg" id="' + id + '"></div></article>';
  }
  function empty(msg) { return '<div class="mo-empty">' + (msg || "-") + '</div>'; }

  // ---------- SVG 图表 ----------
  function gauge(v, label) {
    v = n(v);
    var W = 260, H = 160, cx = 130, cy = 132, R = 104;
    function pt(val, r) { var a = Math.PI * (1 - val / 100); return [cx + r * Math.cos(a), cy - r * Math.sin(a)]; }
    function arc(a0, a1, color) {
      var p0 = pt(a0, R), p1 = pt(a1, R);
      return '<path d="M' + p0[0].toFixed(1) + ' ' + p0[1].toFixed(1) + ' A' + R + ' ' + R + ' 0 0 1 ' + p1[0].toFixed(1) + ' ' + p1[1].toFixed(1) + '" stroke="' + color + '" stroke-width="16" fill="none" stroke-linecap="butt"/>';
    }
    var s = '<svg viewBox="0 0 ' + W + ' ' + H + '" class="mo-gauge">';
    s += arc(0, 24.5, "#ff3b5c") + arc(25.5, 44.5, "#ff8a3d") + arc(45.5, 54.5, "#ffc857") + arc(55.5, 74.5, "#9be36b") + arc(75.5, 100, "#00f5a0");
    [[0, "0"], [25, "25"], [50, "50"], [75, "75"], [100, "100"]].forEach(function (t) { var p = pt(t[0], R + 16); s += '<text x="' + p[0].toFixed(1) + '" y="' + (p[1] + 3).toFixed(1) + '" class="mo-ax" text-anchor="middle">' + t[1] + '</text>'; });
    if (v !== null) {
      var vv = Math.max(0, Math.min(100, v)), tip = pt(vv, R - 14), b1 = pt(vv + 90 > 100 ? 100 : vv, 0);
      var ang = Math.PI * (1 - vv / 100), px = -Math.sin(ang) * 5, py = -Math.cos(ang) * 5;
      s += '<polygon points="' + tip[0].toFixed(1) + ',' + tip[1].toFixed(1) + ' ' + (cx + px).toFixed(1) + ',' + (cy + py).toFixed(1) + ' ' + (cx - px).toFixed(1) + ',' + (cy - py).toFixed(1) + '" fill="#e8f6ff" style="filter:drop-shadow(0 0 4px rgba(0,229,255,.8))"/>';
      s += '<circle cx="' + cx + '" cy="' + cy + '" r="6" fill="#00e5ff"/>';
    }
    s += '<text x="' + cx + '" y="' + (cy - 30) + '" text-anchor="middle" class="mo-gauge-v">' + (v === null ? "-" : fx(v, 0)) + '</text>';
    s += '<text x="' + cx + '" y="' + (cy - 12) + '" text-anchor="middle" class="mo-gauge-l">' + esc(label || (v === null ? "-" : "")) + '</text>';
    return s + "</svg>";
  }

  function histPremium(h) {
    var pts = h && Array.isArray(h.points) ? h.points : [];
    var vals = pts.map(function (p) { var a = n(p.usdtAdjustedPremiumPct); return a !== null ? a : n(p.premiumPct); });
    if (!pts.length || vals.every(function (v) { return v === null; })) return empty("暂无溢价历史数据 -");
    var W = 520, H = 210, L = 46, Rr = 10, T = 12, B = 28;
    var mx = 0; vals.forEach(function (v) { if (v !== null) mx = Math.max(mx, Math.abs(v)); }); if (mx === 0) mx = 0.01; mx *= 1.15;
    var iw = W - L - Rr, ih = H - T - B, bw = iw / pts.length;
    var y = function (v) { return T + ih / 2 - v / mx * ih / 2; };
    var s = '<svg viewBox="0 0 ' + W + ' ' + H + '">';
    [-mx / 1.15, 0, mx / 1.15].forEach(function (t) { var yy = y(t); s += '<line x1="' + L + '" x2="' + (W - Rr) + '" y1="' + yy.toFixed(1) + '" y2="' + yy.toFixed(1) + '" stroke="' + (t === 0 ? "rgba(232,246,255,.45)" : "rgba(0,229,255,.10)") + '"/>'; s += '<text x="' + (L - 5) + '" y="' + (yy + 3).toFixed(1) + '" text-anchor="end" class="mo-ax">' + (t > 0 ? "+" : "") + t.toFixed(3) + '</text>'; });
    pts.forEach(function (p, i) {
      var v = vals[i], x = L + i * bw;
      if (v !== null) {
        var y0 = y(0), y1 = y(v), top = Math.min(y0, y1), hgt = Math.max(1, Math.abs(y1 - y0));
        s += '<rect x="' + (x + bw * 0.18).toFixed(1) + '" y="' + top.toFixed(1) + '" width="' + (bw * 0.64).toFixed(1) + '" height="' + hgt.toFixed(1) + '" rx="1.5" fill="' + (v >= 0 ? "#00f5a0" : "#ff3b7f") + '" opacity="' + (p.inProgress ? ".55" : ".9") + '"><title>' + esc(p.timeBj || "") + (p.inProgress ? "（进行中）" : "") + "  USDT修正溢价 " + pctS(v, 4) + "  原始 " + pctS(p.premiumPct, 4) + '</title></rect>';
      }
      if (i % 4 === 0 || i === pts.length - 1) s += '<text x="' + (x + bw / 2).toFixed(1) + '" y="' + (H - 9) + '" text-anchor="middle" class="mo-ax">' + esc(String(p.timeBj || "").slice(11, 16)) + '</text>';
    });
    return s + "</svg>";
  }

  function lsLines(h) {
    var pts = h && Array.isArray(h.points) ? h.points : [];
    if (!pts.length) return empty("暂无多空比历史数据 -");
    var W = 520, H = 210, L = 40, Rr = 12, T = 12, B = 28;
    var all = [];
    pts.forEach(function (p) { [n(p.topTraderPositionRatio), n(p.globalAccountRatio)].forEach(function (v) { if (v !== null) all.push(v); }); });
    if (!all.length) return empty("暂无多空比历史数据 -");
    var mn = Math.min.apply(null, all), mx = Math.max.apply(null, all); var pad = Math.max(0.05, (mx - mn) * 0.15); mn -= pad; mx += pad;
    var iw = W - L - Rr, ih = H - T - B;
    var X = function (i) { return L + (pts.length === 1 ? iw / 2 : i * iw / (pts.length - 1)); };
    var Y = function (v) { return T + (mx - v) / (mx - mn) * ih; };
    var s = '<svg viewBox="0 0 ' + W + ' ' + H + '">';
    for (var g = 0; g <= 4; g++) { var tv = mn + (mx - mn) * g / 4, yy = Y(tv); s += '<line x1="' + L + '" x2="' + (W - Rr) + '" y1="' + yy.toFixed(1) + '" y2="' + yy.toFixed(1) + '" stroke="rgba(0,229,255,.10)"/>'; s += '<text x="' + (L - 5) + '" y="' + (yy + 3).toFixed(1) + '" text-anchor="end" class="mo-ax">' + tv.toFixed(2) + '</text>'; }
    // 剪刀差填充
    var up = [], dn = [];
    pts.forEach(function (p, i) { var a = n(p.topTraderPositionRatio), b = n(p.globalAccountRatio); if (a !== null && b !== null) { up.push(X(i).toFixed(1) + "," + Y(a).toFixed(1)); dn.unshift(X(i).toFixed(1) + "," + Y(b).toFixed(1)); } });
    if (up.length > 1) s += '<polygon points="' + up.concat(dn).join(" ") + '" fill="rgba(139,108,255,.16)"/>';
    function line(key, color) {
      var d = "", pen = false, dots = "";
      pts.forEach(function (p, i) { var v = n(p[key]); if (v === null) { pen = false; return; } d += (pen ? "L" : "M") + X(i).toFixed(1) + " " + Y(v).toFixed(1) + " "; pen = true; dots += '<circle cx="' + X(i).toFixed(1) + '" cy="' + Y(v).toFixed(1) + '" r="2.4" fill="' + color + '"><title>' + esc(p.timeBj || "") + "  " + fx(v, 3) + '</title></circle>'; });
      return '<path d="' + d + '" fill="none" stroke="' + color + '" stroke-width="2.2" stroke-linejoin="round" style="filter:drop-shadow(0 0 3px ' + color + ')"/>' + dots;
    }
    s += line("globalAccountRatio", "#ffc857") + line("topTraderPositionRatio", "#00e5ff");
    pts.forEach(function (p, i) { if (i % 4 === 0 || i === pts.length - 1) s += '<text x="' + X(i).toFixed(1) + '" y="' + (H - 9) + '" text-anchor="middle" class="mo-ax">' + esc(String(p.timeBj || "").slice(11, 16)) + '</text>'; });
    return s + "</svg>";
  }

  function gammaChart(st, db) {
    var rows = st && Array.isArray(st.strikes) ? st.strikes : [];
    if (!rows.length) return empty("暂无 Deribit 行权价数据 -");
    var W = 560, H = 220, L = 50, Rr = 10, T = 10, B = 34;
    var mx = 0; rows.forEach(function (r) { mx = Math.max(mx, n(r.callGammaUsdPer1Pct) || 0, n(r.putGammaUsdPer1Pct) || 0); }); if (!mx) mx = 1;
    var iw = W - L - Rr, ih = H - T - B, bw = iw / rows.length;
    var Y = function (v) { return T + ih - v / mx * ih; };
    var ks = rows.map(function (r) { return n(r.strike); });
    function xOfStrike(k) { // 线性插值到柱中心
      if (k === null) return null;
      if (k <= ks[0]) return L + bw / 2;
      if (k >= ks[ks.length - 1]) return L + (ks.length - 0.5) * bw;
      for (var i = 0; i < ks.length - 1; i++) { if (k >= ks[i] && k <= ks[i + 1]) { var f = ks[i + 1] === ks[i] ? 0 : (k - ks[i]) / (ks[i + 1] - ks[i]); return L + (i + 0.5 + f) * bw; } }
      return null;
    }
    var s = '<svg viewBox="0 0 ' + W + ' ' + H + '">';
    for (var g = 0; g <= 3; g++) { var tv = mx * g / 3, yy = Y(tv); s += '<line x1="' + L + '" x2="' + (W - Rr) + '" y1="' + yy.toFixed(1) + '" y2="' + yy.toFixed(1) + '" stroke="rgba(0,229,255,.10)"/>'; s += '<text x="' + (L - 5) + '" y="' + (yy + 3).toFixed(1) + '" text-anchor="end" class="mo-ax">' + usd(tv) + '</text>'; }
    rows.forEach(function (r, i) {
      var x = L + i * bw, c = n(r.callGammaUsdPer1Pct), p = n(r.putGammaUsdPer1Pct);
      var tip = "行权价 " + fx(r.strike, 0) + "  Call OI " + fx(r.callOI, 0) + " / Put OI " + fx(r.putOI, 0) + "  Call Γ " + usd(c) + " / Put Γ " + usd(p);
      if (c !== null) s += '<rect x="' + (x + bw * 0.12).toFixed(1) + '" y="' + Y(c).toFixed(1) + '" width="' + (bw * 0.36).toFixed(1) + '" height="' + Math.max(0, T + ih - Y(c)).toFixed(1) + '" fill="#00f5a0" opacity=".85"><title>' + esc(tip) + '</title></rect>';
      if (p !== null) s += '<rect x="' + (x + bw * 0.52).toFixed(1) + '" y="' + Y(p).toFixed(1) + '" width="' + (bw * 0.36).toFixed(1) + '" height="' + Math.max(0, T + ih - Y(p)).toFixed(1) + '" fill="#ff3b7f" opacity=".85"><title>' + esc(tip) + '</title></rect>';
      var step = rows.length > 24 ? 4 : rows.length > 14 ? 3 : 2;
      if (i % step === 0) s += '<text x="' + (x + bw / 2).toFixed(1) + '" y="' + (H - 14) + '" text-anchor="middle" class="mo-ax">' + (r.strike >= 1000 ? (r.strike / 1000) + "k" : r.strike) + '</text>';
    });
    var marks = [[n(st.indexUsd), "#e8f6ff", "指数"], [n(get(db, "weekly.maxPain")), "#ffc857", "周痛点"], [n(get(db, "monthly.maxPain")), "#8b6cff", "月痛点"]].filter(function (m) { return m[0] !== null; });
    marks.forEach(function (m) { var x = xOfStrike(m[0]); if (x === null) return; s += '<line x1="' + x.toFixed(1) + '" x2="' + x.toFixed(1) + '" y1="' + T + '" y2="' + (T + ih) + '" stroke="' + m[1] + '" stroke-width="1.4" stroke-dasharray="4 3"/>'; });
    return s + "</svg>";
  }

  function liqBars(lq) {
    var t = lq && lq.totals; if (!t) return empty("暂无爆仓数据 -");
    var out = "";
    ["1h", "4h", "24h"].forEach(function (w) {
      var d = t[w] || {}, L = n(d.longUsd), S = n(d.shortUsd), tot = (L || 0) + (S || 0);
      var lp = tot > 0 && L !== null ? L / tot * 100 : null, sp = tot > 0 && S !== null ? S / tot * 100 : null;
      out += '<div class="mo-liq"><div class="mo-liq-h"><b>' + w + '</b><span class="mono">合计 ' + usd(d.totalUsd) + (d.complete === false ? " · 部分" : "") + '</span></div>' +
        '<div class="mo-split">' + (lp === null ? '<i class="na" style="width:100%"></i>' : '<i class="lg" style="width:' + lp.toFixed(1) + '%"></i><i class="sh" style="width:' + sp.toFixed(1) + '%"></i>') + '</div>' +
        '<div class="mo-liq-f mono"><span class="dn">多爆 ' + usd(L) + (lp === null ? "" : " · " + lp.toFixed(0) + "%") + '</span><span class="up">空爆 ' + usd(S) + (sp === null ? "" : " · " + sp.toFixed(0) + "%") + '</span></div></div>';
    });
    var by = lq.bySymbol || {};
    var syms = Array.isArray(lq.symbols) ? lq.symbols : Object.keys(by);
    if (syms.length) {
      out += '<div class="mo-tblwrap"><table class="mo-tbl"><thead><tr><th>币种</th><th>24h 多爆</th><th>24h 空爆</th><th>4h 多/空</th></tr></thead><tbody>' + syms.map(function (s) {
        var w = get(by, s + ".windows") || {};
        return '<tr><td>' + esc(s) + '</td><td class="mono dn">' + usd(get(w, "24h.longUsd")) + '</td><td class="mono up">' + usd(get(w, "24h.shortUsd")) + '</td><td class="mono">' + usd(get(w, "4h.longUsd")) + ' / ' + usd(get(w, "4h.shortUsd")) + '</td></tr>';
      }).join("") + '</tbody></table></div>';
    }
    return out;
  }

  var SECTOR_CN = { DeFi: "DeFi", Meme: "Meme", SOL_eco: "SOL 生态", L1: "L1 公链", L2: "L2", AI: "AI", RWA: "RWA" };
  function sectorTiles(br) {
    var sec = br && br.sectors; if (!sec) return empty("暂无板块数据 -");
    var order = Array.isArray(br.sectorRanking) && br.sectorRanking.length ? br.sectorRanking : Object.keys(sec);
    Object.keys(sec).forEach(function (k) { if (order.indexOf(k) < 0) order.push(k); });
    var mx = 0; order.forEach(function (k) { var v = n(get(sec, k + ".averageChange24hPct")); if (v !== null) mx = Math.max(mx, Math.abs(v)); }); if (!mx) mx = 1;
    return '<div class="mo-sectors">' + order.map(function (k, i) {
      var s = sec[k] || {}, v = n(s.averageChange24hPct), a = v === null ? 0 : Math.min(1, Math.abs(v) / mx);
      var bg = v === null ? "rgba(134,163,194,.10)" : v >= 0 ? "rgba(0,245,160," + (0.10 + 0.55 * a).toFixed(2) + ")" : "rgba(255,59,127," + (0.10 + 0.55 * a).toFixed(2) + ")";
      var syms = s.symbols || {}, top = null;
      Object.keys(syms).forEach(function (c) { var x = n(syms[c]); if (x !== null && (top === null || x > top[1])) top = [c, x]; });
      return '<div class="mo-sector" style="background:' + bg + '"><div class="mo-sec-top"><b>' + esc(SECTOR_CN[k] || k) + '</b><span class="mono">#' + (i + 1) + '</span></div>' +
        '<div class="mo-sec-v mono ' + cls(v) + '">' + pctS(v) + '</div>' +
        '<div class="mo-sec-s">上涨 ' + (n(s.advancing) === null ? "-" : s.advancing) + '/' + (n(s.count) === null ? "-" : s.count) + ' · 相对BTC ' + (n(s.vsBtcPctPoints) === null ? "-" : fx(s.vsBtcPctPoints, 2, true) + "pp") + '</div>' +
        '<div class="mo-sec-s">领涨 ' + (top ? esc(top[0]) + ' <span class="mono ' + cls(top[1]) + '">' + pctS(top[1]) + '</span>' : "-") + '</div></div>';
    }).join("") + '</div>';
  }

  var PM_CN = { "25 bps increase": "加息25bp", "50+ bps increase": "加息≥50bp", "No change": "维持不变", "25 bps decrease": "降息25bp", "50+ bps decrease": "降息≥50bp" };
  function pmBlock(pm) {
    if (!pm || !pm.categories) return empty("暂无 Polymarket 数据 -");
    var out = "";
    var fed = pm.categories.fed || [];
    fed.slice(0, 2).forEach(function (e) {
      var ms = (e.markets || []).slice().sort(function (a, b) { return (n(b.probabilityPct) || -1) - (n(a.probabilityPct) || -1); });
      out += '<div class="mo-pm-ev"><div class="mo-pm-t">美联储 · ' + esc(/January/.test(e.event) ? "1月议息" : /March/.test(e.event) ? "3月议息" : e.event) + '</div>' + ms.map(function (m) {
        var p = n(m.probabilityPct);
        return '<div class="mo-pm"><span>' + esc(PM_CN[m.label] || m.label || m.question || "-") + '</span><i><b style="width:' + (p === null ? 0 : Math.max(0, Math.min(100, p))) + '%"></b></i><em class="mono">' + (p === null ? "-" : p.toFixed(1) + "%") + '</em></div>';
      }).join("") + '</div>';
    });
    ["bitcoin", "ethereum", "inflation", "recession"].forEach(function (c) {
      (pm.categories[c] || []).slice(0, c === "bitcoin" ? 2 : 1).forEach(function (e) {
        var ms = (e.markets || []).slice(0, 5);
        out += '<div class="mo-pm-ev"><div class="mo-pm-t">' + esc(e.event || "-") + '</div>' + ms.map(function (m) {
          var p = n(m.probabilityPct);
          return '<div class="mo-pm"><span>' + esc(m.label || (m.question || "-").slice(0, 40)) + (m.label ? "" : (m.outcome ? " · " + esc(m.outcome) : "")) + '</span><i><b style="width:' + (p === null ? 0 : Math.max(0, Math.min(100, p))) + '%"></b></i><em class="mono">' + (p === null ? "-" : p.toFixed(1) + "%") + '</em></div>';
        }).join("") + '</div>';
      });
    });
    return out || empty("-");
  }

  var FG_CN = { "Extreme Fear": "极度恐惧", "Fear": "恐惧", "Neutral": "中性", "Greed": "贪婪", "Extreme Greed": "极度贪婪" };

  function hlCard(hl) {
    hl = hl || {};
    var coins = hl.coins || {};
    var order = ["BTC", "ETH", "SOL", "HYPE", "ZEC", "XRP", "DOGE", "BNB", "LINK", "AVAX", "ADA", "LTC", "UNI", "ENA", "SUI", "FIL", "PEPE", "WLD", "AAVE", "ARB", "TSLA", "MU", "SKHYNIX", "NVDA", "SOXL", "SNDK", "XAU", "XAG", "CL"];
    var keys = order.filter(function (k) { return coins[k]; }).concat(Object.keys(coins).filter(function (k) { return order.indexOf(k) < 0; }));
    function cl(c) { if (!c) return "-"; return fx(c.price, n(c.price) !== null && Math.abs(n(c.price)) < 1 ? 6 : 2) + ' <span class="mo-dim">' + pctS(c.distancePct, 1) + '</span><br><span class="mo-dim">' + usd(c.notionalUsd) + '</span>'; }
    var rows = keys.map(function (k) {
      var c = coins[k] || {}, sm = c.smartMoney || {}, lm = c.liquidationMap || {};
      var net = n(sm.netNotionalUsd), chg = n(sm.netNotionalChangeUsd);
      return '<tr><td>' + esc(k) + (c.dex && c.dex !== "main" ? ' <span class="mo-dim">' + esc(c.dex) + '</span>' : '') + '</td>' +
        '<td class="mono ' + cls(c.fundingRatePct) + '">' + pctS(c.fundingRatePct, 4) + '</td>' +
        '<td class="mono">' + usd(c.openInterestUsd) + '</td>' +
        '<td class="mono ' + cls(c.premiumPct) + '">' + pctS(c.premiumPct, 3) + '</td>' +
        '<td class="mono ' + cls(net) + '">' + usd(net) + '</td>' +
        '<td class="mono">' + (n(sm.longPct) === null ? "-" : fx(sm.longPct, 1) + " / " + fx(sm.shortPct, 1)) + '</td>' +
        '<td class="mono">' + (n(sm.walletCount) === null ? "-" : sm.walletCount) + '</td>' +
        '<td class="mono ' + cls(chg) + '">' + usd(chg) + '</td>' +
        '<td class="mono">' + cl(lm.nearestLongLiqCluster) + '</td>' +
        '<td class="mono">' + cl(lm.nearestShortLiqCluster) + '</td></tr>';
    }).join("");
    var smm = hl.smartMoney || {};
    var status = hl.available === true ? (hl.stale === true ? '数据过期' : '实时') : '暂无数据';
    var body = '<div class="mo-s">聪明钱钱包 ' + (n(smm.walletCount) === null ? "-" : smm.walletCount) + ' 个（成功读取 ' + (n(smm.walletsFetched) === null ? "-" : smm.walletsFetched) + '）· 采集 ' + esc(hl.generatedAt || "-") + ' · ' + status + '</div>' +
      (rows ? '<div class="mo-tblwrap"><table class="mo-tbl"><thead><tr><th>币种</th><th>资金费率/时</th><th>持仓量</th><th>溢价</th><th>聪明钱净多空</th><th>多% / 空%</th><th>钱包数</th><th>净变化</th><th>最近多单爆仓簇</th><th>最近空单爆仓簇</th></tr></thead><tbody>' + rows + '</tbody></table></div>' : empty("Hyperliquid 数据暂无 -"));
    body += '<div class="mo-note">聪明钱 = Hyperliquid 排行榜持续盈利钱包（账户≥10万U、历史与近30天盈利）；净多空 = 多单名义价值 − 空单名义价值；爆仓簇为这些钱包爆仓价按 0.5% 聚类，仅统计距现价 50% 以内。xyz 为 Hyperliquid 股票/商品市场。仅观察，缺失显示 “-”。</div>';
    return '<div class="mo-group-t"><span class="sec-mark"></span>Hyperliquid 链上数据</div><div class="mo-grid mo-grid-hl">' + card("Hyperliquid 聪明钱持仓 · 资金费率 · 爆仓价地图", body, hl.generatedAt ? esc(hhmm(hl.generatedAt)) : "-") + '</div>';
  }

  function render() {
    var body = document.getElementById("moBody");
    if (!obs) { body.innerHTML = '<div class="mo-empty">观察台数据读取中… ' + (loadErr ? "（" + esc(loadErr) + "）" : "") + '</div>'; return; }
    var o = obs, cp = o.coinbasePremium || {}, ls = get(o, "longShort.symbols") || {}, fu = o.funding || {}, fg = o.fearGreed || {}, br = o.breadth || {}, db = get(o, "deribit.BTC") || {}, de = get(o, "deribit.ETH") || {}, cme = o.cmeBTC || {}, lq = o.liquidations || {}, ch = o.charts || {};
    var sig = JSON.stringify(o);
    var premAdj = n(get(cp, "comparisons.binanceSpot.usdtAdjustedPremiumPct"));
    var premRaw = n(cp.premiumPct);
    var btcLS = ls.BTC || {}, ethLS = ls.ETH || {};
    var ov = br.overall || {};
    var srcs = o.sources || {}, srcOk = Object.keys(srcs).filter(function (k) { return srcs[k] && (srcs[k].status === "ok" || srcs[k].status === "partial"); }).length, srcN = Object.keys(srcs).length;
    document.getElementById("moGen").textContent = o.generatedAt ? o.generatedAt + " 北京" : "-";
    document.getElementById("moSrc").textContent = srcN ? "数据源 " + srcOk + "/" + srcN + " 正常" : "数据源 -";
    if (sig === lastSig && body.childElementCount > 1) return;
    lastSig = sig;

    var html = "";
    // KPI 脉冲条
    html += '<div class="mo-pulse">' +
      kpi("Coinbase BTC 溢价", pctS(premRaw, 3), "USDT修正 " + '<span class="' + cls(premAdj) + '">' + pctS(premAdj, 3) + "</span>", cls(premRaw)) +
      kpi("BTC 大户/散户剪刀差", n(btcLS.scissorGapPctPoints) === null ? "-" : fx(btcLS.scissorGapPctPoints, 2, true) + "pp", "大户多 " + fx(btcLS.topTraderLongPct, 1) + "% · 散户多 " + fx(btcLS.globalLongPct, 1) + "%", cls(btcLS.scissorGapPctPoints)) +
      kpi("恐慌贪婪指数", n(fg.value) === null ? "-" : fx(fg.value, 0), esc(FG_CN[fg.classification] || fg.classification || "-") + " · 前值 " + fx(fg.previousValue, 0), n(fg.value) === null ? "" : fg.value < 45 ? "dn" : fg.value > 55 ? "up" : "") +
      kpi("OKX 负费率占比", pctS(get(fu, "okx.trackedCrypto.negativeFundingPct"), 1).replace("+", ""), "币安 " + fx(get(fu, "binance.trackedCrypto.negativeFundingPct"), 1) + "% · Bybit " + fx(get(fu, "bybit.trackedCrypto.negativeFundingPct"), 1) + "%") +
      kpi("市场宽度 涨/跌", (n(ov.advancing) === null ? "-" : ov.advancing) + " / " + (n(ov.declining) === null ? "-" : ov.declining), "OKX " + fx(ov.count, 0) + " 币 · 中位 " + pctS(ov.medianChange24hPct)) +
      kpi("OKX 6币 24h 爆仓", usd(get(lq, "totals.24h.totalUsd")), "多 " + usd(get(lq, "totals.24h.longUsd")) + " · 空 " + usd(get(lq, "totals.24h.shortUsd"))) +
      kpi("Deribit BTC DVOL", fx(db.dvol, 2), "ETH " + fx(de.dvol, 2) + " · P/C " + fx(db.putCallOIRatio, 2)) +
      kpi("CME BTC 基差", pctS(get(cme, "basis.basisPct"), 3), "年化 " + pctS(get(cme, "basis.annualizedBasisPct"), 2)) +
      '</div>';

    // 实时画面
    html += '<div class="mo-group-t"><span class="sec-mark"></span>实时画面</div><div class="mo-charts">' +
      chartBox("恐慌贪婪指数", fg.timeBj ? hhmm(fg.timeBj) : "-", "moGauge") +
      chartBox("Coinbase BTC 溢价 · 24h 小时线", ch.coinbasePremium24h ? esc((ch.coinbasePremium24h.referenceSource || "").replace(" 1H", "")) : "-", "moPrem", '<i class="g"></i>正溢价 <i class="r"></i>负溢价 <span>USDT 修正后 %</span>') +
      chartBox("BTC 大户 vs 散户多空比 · 24h", "Binance 1h", "moLS", '<i class="c"></i>大户持仓多空比 <i class="a"></i>全市场账户多空比（散户代理）') +
      chartBox("Deribit BTC 关键行权价 Gamma", "", "moGamma", '<i class="g"></i>Call Gamma <i class="r"></i>Put Gamma <i class="w"></i>指数 ' + fx(get(ch, "deribitBTCStrikes.indexUsd") !== null ? get(ch, "deribitBTCStrikes.indexUsd") : db.indexUsd, 0) + ' <i class="y"></i>周度最大痛点 ' + fx(get(db, "weekly.maxPain"), 0) + ' <i class="v"></i>月度最大痛点 ' + fx(get(db, "monthly.maxPain"), 0)) +
      '</div>';

    // 1 爆仓与情绪
    var lsRows = ["BTC", "ETH"].map(function (s) { var x = ls[s] || {}; return '<tr><td>' + s + '</td><td class="mono">' + fx(x.topTraderPositionRatio, 3) + '</td><td class="mono">' + fx(x.globalAccountRatio, 3) + '</td><td class="mono ' + cls(x.scissorGapPctPoints) + '">' + (n(x.scissorGapPctPoints) === null ? "-" : fx(x.scissorGapPctPoints, 2, true) + "pp") + '</td><td class="mono ' + cls(n(x.takerBuySellRatio) === null ? null : x.takerBuySellRatio - 1) + '">' + fx(x.takerBuySellRatio, 3) + '</td></tr>'; }).join("");
    var extraLS = Object.keys(ls).filter(function (s) { return s !== "BTC" && s !== "ETH"; }).map(function (s) { var x = ls[s] || {}; return '<tr><td>' + esc(s) + '</td><td class="mono">' + fx(x.topTraderPositionRatio, 3) + '</td><td class="mono">' + fx(x.globalAccountRatio, 3) + '</td><td class="mono ' + cls(x.scissorGapPctPoints) + '">' + (n(x.scissorGapPctPoints) === null ? "-" : fx(x.scissorGapPctPoints, 2, true) + "pp") + '</td><td class="mono ' + cls(n(x.takerBuySellRatio) === null ? null : x.takerBuySellRatio - 1) + '">' + fx(x.takerBuySellRatio, 3) + '</td></tr>'; }).join("");
    var fundRows = ["okx", "binance", "bybit"].map(function (ex) {
      var t = get(fu, ex + ".trackedCrypto") || {};
      var b = get(fu, ex + ".symbols.BTC.fundingRatePct"), e = get(fu, ex + ".symbols.ETH.fundingRatePct");
      return '<tr><td>' + ({ okx: "OKX", binance: "币安", bybit: "Bybit" }[ex]) + '</td><td class="mono ' + cls(b) + '">' + pctS(b, 4) + '</td><td class="mono ' + cls(e) + '">' + pctS(e, 4) + '</td><td class="mono">' + (n(t.negativeFundingPct) === null ? "-" : fx(t.negativeFundingPct, 1) + "%") + '</td><td class="mono">' + pctS(t.averageFundingRatePct, 4) + '</td></tr>';
    }).join("");
    var cmp = cp.comparisons || {};
    var premRows = [["binanceSpot", "币安现货"], ["binancePerp", "币安永续"], ["okxSpot", "OKX 现货"], ["okxPerp", "OKX 永续"]].map(function (r) { var x = cmp[r[0]] || {}; return '<tr><td>' + r[1] + '</td><td class="mono">' + fx(x.price, 1) + '</td><td class="mono ' + cls(x.premiumPct) + '">' + pctS(x.premiumPct, 3) + '</td><td class="mono ' + cls(x.usdtAdjustedPremiumPct) + '">' + pctS(x.usdtAdjustedPremiumPct, 3) + '</td></tr>'; }).join("");
    html += '<div class="mo-group-t"><span class="sec-mark"></span>爆仓与情绪</div><div class="mo-grid">' +
      card("Coinbase BTC 溢价", '<div class="mo-big mono ' + cls(premRaw) + '">' + pctS(premRaw, 4) + '</div><div class="mo-s">Coinbase ' + fx(get(cp, "coinbase.priceUsd"), 1) + ' · USDT/USD ' + fx(cp.usdtUsd, 5) + '</div><div class="mo-tblwrap"><table class="mo-tbl"><thead><tr><th>参考</th><th>价格</th><th>溢价</th><th>USDT修正</th></tr></thead><tbody>' + premRows + '</tbody></table></div>') +
      card("大户 / 散户多空剪刀差", '<div class="mo-tblwrap"><table class="mo-tbl"><thead><tr><th>币种</th><th>大户持仓比</th><th>散户账户比</th><th>剪刀差</th><th>主动买卖比</th></tr></thead><tbody>' + lsRows + extraLS + '</tbody></table></div><div class="mo-note">15m 周期 · 全市场账户比作为散户代理</div>') +
      card("恐慌贪婪 & 情绪", '<div class="mo-fg-mini">' + gauge(fg.value, FG_CN[fg.classification] || fg.classification || "-") + '</div>' + row("较前值", n(fg.change) === null ? "-" : fx(fg.change, 0, true), cls(fg.change)) + row("更新时间", fg.timeBj ? esc(hhmm(fg.timeBj)) : "-")) +
      card("多所资金费率", '<div class="mo-tblwrap"><table class="mo-tbl"><thead><tr><th>交易所</th><th>BTC</th><th>ETH</th><th>负费率占比</th><th>平均</th></tr></thead><tbody>' + fundRows + '</tbody></table></div><div class="mo-note">统计范围：八号跟踪的 20 个币 · 单次结算费率</div>') +
      card("OKX 6 币爆仓", liqBars(lq), "BTC ETH SOL XRP ZEC UNI") +
      '</div>';

    // 2 市场宽度与板块
    html += '<div class="mo-group-t"><span class="sec-mark"></span>市场宽度与七大板块 24h 轮动</div><div class="mo-grid mo-grid-breadth">' +
      card("OKX 市场宽度", '<div class="mo-breadth">' +
        '<div><span>涨跌家数比</span><b class="mono">' + fx(ov.advanceDeclineRatio, 2) + '</b></div>' +
        '<div><span>上涨占比</span><b class="mono">' + (n(ov.advancingPct) === null ? "-" : fx(ov.advancingPct, 1) + "%") + '</b></div>' +
        '<div><span>中位涨跌幅</span><b class="mono ' + cls(ov.medianChange24hPct) + '">' + pctS(ov.medianChange24hPct) + '</b></div>' +
        '<div><span>涨超 +5%</span><b class="mono up">' + (n(ov.upOver5PctCount) === null ? "-" : ov.upOver5PctCount) + '</b></div>' +
        '<div><span>跌超 -5%</span><b class="mono dn">' + (n(ov.downOver5PctCount) === null ? "-" : ov.downOver5PctCount) + '</b></div>' +
        '<div><span>负费率占比</span><b class="mono">' + (n(ov.negativeFundingPct) === null ? "-" : fx(ov.negativeFundingPct, 1) + "%") + '</b></div>' +
        '</div><div class="mo-split mo-split-ad">' + (n(ov.advancing) !== null && n(ov.declining) !== null && (ov.advancing + ov.declining) > 0 ? '<i class="sh" style="width:' + (ov.advancing / (ov.advancing + ov.declining) * 100).toFixed(1) + '%"></i><i class="lg" style="width:' + (ov.declining / (ov.advancing + ov.declining) * 100).toFixed(1) + '%"></i>' : '<i class="na" style="width:100%"></i>') + '</div>' +
        '<div class="mo-note">跟踪 20 币：涨 ' + (n(get(br, "trackedCrypto.advancing")) === null ? "-" : get(br, "trackedCrypto.advancing")) + ' / 跌 ' + (n(get(br, "trackedCrypto.declining")) === null ? "-" : get(br, "trackedCrypto.declining")) + ' · 24h 成交额 ≥ 500 万 USDT</div>') +
      card("七大板块 24h 轮动", sectorTiles(br), "按强弱排序") +
      '</div>';

    // 3 期权与宏观
    function optRows(x) {
      return ["nearest", "weekly", "monthly"].map(function (k, i) { var e = x[k] || {}; return '<tr><td>' + ["最近", "周度", "月度"][i] + ' <span class="mo-dim">' + esc(e.expiry || "-") + '</span></td><td class="mono">' + fx(e.maxPain, 0) + '</td><td class="mono ' + cls(e.maxPainDistancePct) + '">' + pctS(e.maxPainDistancePct) + '</td><td class="mono">' + fx(e.putCallOIRatio, 2) + '</td><td class="mono ' + cls(e.skew25dPutMinusCallVolPoints) + '">' + fx(e.skew25dPutMinusCallVolPoints, 2, true) + '</td></tr>'; }).join("");
    }
    function optCard(name, x) {
      return card("Deribit " + name + " 期权", '<div class="mo-mini3"><div><span>DVOL</span><b class="mono">' + fx(x.dvol, 2) + '</b></div><div><span>P/C 持仓比</span><b class="mono">' + fx(x.putCallOIRatio, 3) + '</b></div><div><span>25D 偏度</span><b class="mono ' + cls(get(x, "skew.putMinusCallVolPoints")) + '">' + fx(get(x, "skew.putMinusCallVolPoints"), 2, true) + '</b></div></div>' +
        '<div class="mo-tblwrap"><table class="mo-tbl"><thead><tr><th>到期</th><th>最大痛点</th><th>偏离</th><th>P/C</th><th>25D偏度</th></tr></thead><tbody>' + optRows(x) + '</tbody></table></div><div class="mo-note">偏离 = 最大痛点相对 Deribit 指数 · 偏度正值表示看跌期权更贵</div>');
    }
    var gap = cme.latestWeekendGap || {};
    var unf = Array.isArray(cme.unfilledGaps) ? cme.unfilledGaps.length : null;
    html += '<div class="mo-group-t"><span class="sec-mark"></span>期权与宏观预测</div><div class="mo-grid">' +
      optCard("BTC", db) + optCard("ETH", de) +
      card("CME BTC 期货", row("合约", esc(cme.contract || "-")) + row("CME 价格", fx(cme.priceUsd, 0)) + row("基差", usd(get(cme, "basis.basisUsd")) === "-" ? "-" : fx(get(cme, "basis.basisUsd"), 1) + " · " + pctS(get(cme, "basis.basisPct"), 3), cls(get(cme, "basis.basisPct"))) + row("年化基差", pctS(get(cme, "basis.annualizedBasisPct"), 2)) +
        row("最近周末缺口", gap.direction ? ({ none: "无缺口", up: "向上", down: "向下" }[gap.direction] || esc(gap.direction)) + (gap.direction !== "none" ? " " + pctS(gap.gapPct) : "") : "-") +
        row("缺口区间", n(gap.lower) === null ? "-" : fx(gap.lower, 0) + " – " + fx(gap.upper, 0)) + row("未回补缺口", unf === null ? "-" : unf + " 个") + row("报价时间", cme.quoteTimeBj ? esc(hhmm(cme.quoteTimeBj)) : "-") + '<div class="mo-note">Yahoo 期货报价通常有延迟</div>') +
      card("Polymarket 宏观赔率", pmBlock(o.polymarket)) +
      '</div>';

    html += hlCard(o.hyperliquid);

    var errs = Array.isArray(o.errors) ? o.errors : [];
    html += '<div class="mo-foot">数据来自公开接口实时采集，缺失项显示 “-”，不做填充。' + (errs.length ? ' 当前 ' + errs.length + ' 项来源异常：' + esc(errs.slice(0, 3).map(function (e) { return e.factor || e.source; }).join("、")) : " 所有来源正常。") + ' 时间为北京时间 (UTC+8)。</div>';
    body.innerHTML = html;
    var set = function (id, h) { var el = document.getElementById(id); if (el) el.innerHTML = h; };
    set("moGauge", gauge(fg.value, FG_CN[fg.classification] || fg.classification || "-"));
    set("moPrem", histPremium(ch.coinbasePremium24h));
    set("moLS", lsLines(ch.longShortBTC24h));
    set("moGamma", gammaChart(ch.deribitBTCStrikes, db));
  }

  // 实时跳动：BTC 现价与北京时钟
  function tickLive() {
    var px = document.getElementById("moBtcPx"), ck = document.getElementById("moClock"), age = document.getElementById("moAge");
    if (ck) ck.textContent = bjNow();
    try {
      var w = window.__N3, p = w && w.prices ? Number(w.prices.BTC) : NaN;
      if (px) {
        if (isFinite(p) && p > 0) {
          var t = p.toLocaleString("en-US", { maximumFractionDigits: 1 });
          if (px.textContent !== t) { var prev = Number(px.getAttribute("data-v")); px.textContent = t; px.setAttribute("data-v", p); if (isFinite(prev) && prev !== p) { px.classList.remove("up", "dn"); px.classList.add(p > prev ? "up" : "dn"); } }
        } else if (obs && n(get(obs, "coinbasePremium.coinbase.priceUsd")) !== null) { px.textContent = Number(get(obs, "coinbasePremium.coinbase.priceUsd")).toLocaleString("en-US", { maximumFractionDigits: 1 }); }
      }
    } catch (_) {}
    if (age && obs && obs.generatedAt) {
      var t0 = Date.parse(obs.generatedAt.replace(" ", "T") + "+08:00");
      age.textContent = isFinite(t0) ? Math.max(0, Math.round((Date.now() - t0) / 1000)) + " 秒前" : "-";
    }
  }

  load();
  setInterval(load, LOCAL ? 15000 : 30000);
  setInterval(tickLive, 1000);
  tickLive();
})();
