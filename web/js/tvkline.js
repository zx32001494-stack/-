// TradingView Lightweight Charts 5.0.9（Apache-2.0，本地文件 vendor/）画 K 线主图。
// 三个分栏：价格（蜡烛 + MA7/25/99 + 持仓线/计划线/入场区/B·S 标记）、成交量、MACD。
// 时间轴与十字光标时间都按北京时间 (UTC+8) 显示。
import {
  createChart, createSeriesMarkers, createTextWatermark,
  CandlestickSeries, HistogramSeries, LineSeries, LineStyle, CrosshairMode, TickMarkType,
} from "../vendor/lightweight-charts-5.0.9.standalone.production.js";

const UP = "#3ef2a0";
const DOWN = "#ff5d73";
const UP_SOFT = "rgba(62,242,160,0.55)";
const DOWN_SOFT = "rgba(255,93,115,0.55)";
const MA_DEFS = [[7, "#f0c36a"], [25, "#7eb6ff"], [99, "#c084fc"]];

const bjFmt = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", hour12: false,
});
function bjParts(sec) {
  const o = {};
  for (const p of bjFmt.formatToParts(new Date(sec * 1000))) o[p.type] = p.value;
  if (o.hour === "24") o.hour = "00";
  return o;
}
function bjFull(sec) {
  const p = bjParts(sec);
  return `${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}`;
}
function tickFmt(time, type) {
  if (typeof time !== "number") return "";
  const p = bjParts(time);
  switch (type) {
    case TickMarkType.Year: return p.year;
    case TickMarkType.Month: return `${p.year}-${p.month}`;
    case TickMarkType.DayOfMonth: return `${p.month}-${p.day}`;
    default: return `${p.hour}:${p.minute}`;
  }
}

function fmtPrice(v) {
  if (v == null || !Number.isFinite(Number(v))) return "—";
  const a = Math.abs(v);
  const d = a >= 1000 ? 1 : a >= 100 ? 2 : a >= 1 ? 4 : 6;
  return Number(v).toLocaleString("en-US", { maximumFractionDigits: d, minimumFractionDigits: d });
}
function fmtVol(v) {
  const a = Math.abs(Number(v) || 0);
  if (a >= 1e9) return (v / 1e9).toFixed(2) + "B";
  if (a >= 1e6) return (v / 1e6).toFixed(2) + "M";
  if (a >= 1e3) return (v / 1e3).toFixed(1) + "K";
  return Number(v || 0).toFixed(2);
}
function fmtMacd(v) {
  if (v == null || !Number.isFinite(v)) return "—";
  const a = Math.abs(v);
  return v.toFixed(a >= 100 ? 1 : a >= 1 ? 2 : a >= 0.01 ? 4 : 6);
}
function priceFormatFor(p) {
  const a = Math.abs(p || 0);
  const precision = a >= 1000 ? 1 : a >= 100 ? 2 : a >= 1 ? 4 : a >= 0.01 ? 6 : 8;
  return { type: "price", precision, minMove: Math.pow(10, -precision) };
}
function withAlpha(color, alpha) {
  if (alpha == null || alpha >= 1) return color;
  const m = /^#([0-9a-f]{6})$/i.exec(color || "");
  if (!m) return color;
  const n = parseInt(m[1], 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${alpha})`;
}

function sma(bars, n) {
  const out = [];
  let sum = 0;
  for (let i = 0; i < bars.length; i++) {
    sum += bars[i].c;
    if (i >= n) sum -= bars[i - n].c;
    if (i >= n - 1) out.push({ time: bars[i].time, value: sum / n });
  }
  return out;
}
function emaArr(vals, n) {
  const k = 2 / (n + 1);
  const out = [];
  for (let i = 0; i < vals.length; i++) out.push(i ? vals[i] * k + out[i - 1] * (1 - k) : vals[0]);
  return out;
}
function macdCalc(bars) {
  const closes = bars.map((b) => b.c);
  if (!closes.length) return { dif: [], dea: [], hist: [] };
  const ef = emaArr(closes, 12);
  const es = emaArr(closes, 26);
  const dif = ef.map((v, i) => v - es[i]);
  const dea = emaArr(dif, 9);
  return {
    dif: dif.map((v, i) => ({ time: bars[i].time, value: v })),
    dea: dea.map((v, i) => ({ time: bars[i].time, value: dea[i] })),
    hist: dif.map((v, i) => ({ time: bars[i].time, value: v - dea[i], color: v - dea[i] >= 0 ? UP_SOFT : DOWN_SOFT })),
  };
}

function normalize(bars) {
  const out = [];
  for (const b of bars || []) {
    const t = Math.floor(Number(b.ts) / 1000);
    if (!Number.isFinite(t) || t <= 0) continue;
    const row = { time: t, o: Number(b.o), h: Number(b.h), l: Number(b.l), c: Number(b.c), vol: Number(b.vol) || 0 };
    if (out.length && t === out[out.length - 1].time) out[out.length - 1] = row;
    else if (!out.length || t > out[out.length - 1].time) out.push(row);
  }
  return out;
}

// 入场区色带 + 横盘箱体，画在蜡烛下面一层。
class ZonePrimitive {
  constructor() {
    this.series = null;
    this.chart = null;
    this.bands = [];
    this.box = null;
    this._views = [{
      zOrder: () => "bottom",
      renderer: () => ({
        draw: (target) => this._draw(target),
      }),
    }];
  }
  attached(p) { this.series = p.series; this.chart = p.chart; this.requestUpdate = p.requestUpdate; }
  detached() { this.series = null; this.chart = null; }
  setData(bands, box) {
    this.bands = bands || [];
    this.box = box || null;
    if (this.requestUpdate) this.requestUpdate();
  }
  paneViews() { return this._views; }
  _draw(target) {
    const series = this.series;
    const chart = this.chart;
    if (!series || !chart) return;
    target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
      const W = mediaSize.width;
      if (this.box && this.box.from != null && this.box.to != null) {
        const ts = chart.timeScale();
        let x1 = ts.timeToCoordinate(this.box.from);
        let x2 = ts.timeToCoordinate(this.box.to);
        const y1 = series.priceToCoordinate(this.box.hi);
        const y2 = series.priceToCoordinate(this.box.lo);
        if (y1 != null && y2 != null) {
          if (x1 == null) x1 = 0;
          if (x2 == null) x2 = W;
          const half = (ts.options().barSpacing || 6) / 2;
          ctx.fillStyle = "rgba(126,182,255,0.10)";
          ctx.fillRect(x1 - half, y1, (x2 + half) - (x1 - half), y2 - y1);
        }
      }
      ctx.font = "11px 'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif";
      ctx.textAlign = "right";
      ctx.textBaseline = "top";
      for (const band of this.bands) {
        if (band.lo == null || band.hi == null) continue;
        const y1 = series.priceToCoordinate(Math.max(band.lo, band.hi));
        const y2 = series.priceToCoordinate(Math.min(band.lo, band.hi));
        if (y1 == null || y2 == null) continue;
        const h = Math.max(2, y2 - y1);
        ctx.fillStyle = band.fill || "rgba(240,195,106,0.12)";
        ctx.fillRect(0, y1, W, h);
        ctx.save();
        ctx.setLineDash([2, 4]);
        ctx.strokeStyle = band.stroke || "rgba(240,195,106,0.55)";
        ctx.lineWidth = 1;
        ctx.strokeRect(0.5, y1 + 0.5, W - 1, Math.max(1, h - 1));
        ctx.restore();
        if (band.label) {
          const tw = ctx.measureText(band.label).width + 8;
          const ly = Math.min(y1 + 3, mediaSize.height - 16);
          ctx.fillStyle = "rgba(11,18,28,0.78)";
          ctx.fillRect(W - tw - 6, ly, tw, 15);
          ctx.fillStyle = band.stroke || "#f0c36a";
          ctx.fillText(band.label, W - 10, ly + 2);
        }
      }
    });
  }
}

const instances = new WeakMap();

function themeColors() {
  const light = document.documentElement.dataset.theme === "light";
  return light
    ? { bg: "#ffffff", text: "#334155", grid: "rgba(20,40,70,0.07)", border: "rgba(20,40,70,0.18)", sep: "rgba(20,40,70,0.14)", cross: "rgba(40,60,90,0.6)", label: "#334155" }
    : { bg: "#07111e", text: "#b2bdd0", grid: "rgba(142,163,187,0.08)", border: "rgba(142,163,187,0.22)", sep: "rgba(142,163,187,0.18)", cross: "rgba(178,189,208,0.55)", label: "#1b2a3d" };
}

function chartOptions() {
  const t = themeColors();
  return {
    autoSize: true,
    layout: {
      background: { type: "solid", color: t.bg },
      textColor: t.text,
      fontSize: 11,
      panes: { separatorColor: t.sep, separatorHoverColor: "rgba(62,242,160,0.25)", enableResize: true },
    },
    grid: { vertLines: { color: t.grid }, horzLines: { color: t.grid } },
    rightPriceScale: { borderColor: t.border, scaleMargins: { top: 0.08, bottom: 0.06 } },
    timeScale: {
      borderColor: t.border,
      timeVisible: true,
      secondsVisible: false,
      rightOffset: 4,
      tickMarkFormatter: tickFmt,
    },
    localization: {
      locale: "zh-CN",
      timeFormatter: (time) => (typeof time === "number" ? bjFull(time) : String(time)),
    },
    crosshair: {
      mode: CrosshairMode.Normal,
      vertLine: { color: t.cross, labelBackgroundColor: t.label },
      horzLine: { color: t.cross, labelBackgroundColor: t.label },
    },
  };
}

function createInstance(container) {
  const chart = createChart(container, chartOptions());
  const candles = chart.addSeries(CandlestickSeries, {
    upColor: UP, downColor: DOWN, borderVisible: false, wickUpColor: UP, wickDownColor: DOWN,
    priceLineColor: "rgba(178,189,208,0.6)", priceLineStyle: LineStyle.Dotted,
    autoscaleInfoProvider: (original) => {
      const res = original();
      const inst = instances.get(container);
      if (!res || !res.priceRange || !inst || !inst.fitPrices.length) return res;
      let { minValue: min, maxValue: max } = res.priceRange;
      const span0 = max - min || 1;
      for (const v of inst.fitPrices) {
        if (v > max && v - max <= span0 * 1.2) max = v;
        if (v < min && min - v <= span0 * 1.2) min = v;
      }
      res.priceRange.minValue = min;
      res.priceRange.maxValue = max;
      return res;
    },
  }, 0);
  const mas = MA_DEFS.map(([n, color]) => chart.addSeries(LineSeries, {
    color, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false,
  }, 0));
  const zones = new ZonePrimitive();
  candles.attachPrimitive(zones);
  const markers = createSeriesMarkers(candles, []);

  const vol = chart.addSeries(HistogramSeries, {
    priceFormat: { type: "volume" }, priceLineVisible: false, lastValueVisible: false,
  }, 1);
  const macdHist = chart.addSeries(HistogramSeries, {
    priceLineVisible: false, lastValueVisible: false, priceFormat: { type: "price", precision: 2, minMove: 0.01 },
  }, 2);
  const dif = chart.addSeries(LineSeries, { color: "#f0c36a", lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }, 2);
  const dea = chart.addSeries(LineSeries, { color: "#7eb6ff", lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }, 2);

  const panes = chart.panes();
  if (panes.length >= 3) {
    panes[0].setStretchFactor(0.64);
    panes[1].setStretchFactor(0.15);
    panes[2].setStretchFactor(0.21);
    createTextWatermark(panes[1], { horzAlign: "left", vertAlign: "top", lines: [{ text: "成交量", color: "rgba(142,163,187,0.75)", fontSize: 11 }] });
    createTextWatermark(panes[2], { horzAlign: "left", vertAlign: "top", lines: [{ text: "MACD (12, 26, 9)", color: "rgba(142,163,187,0.75)", fontSize: 11 }] });
  }

  let legend = container.parentElement && container.parentElement.querySelector(".tvlegend");
  if (!legend && container.parentElement) {
    legend = document.createElement("div");
    legend.className = "tvlegend";
    container.parentElement.appendChild(legend);
  }

  const inst = {
    chart, candles, mas, vol, macdHist, dif, dea, zones, markers, legend,
    bars: [], priceLines: [], fitPrices: [], key: "", theme: document.documentElement.dataset.theme || "dark",
    maData: [], macd: null, hoverTime: null,
  };
  chart.subscribeCrosshairMove((param) => {
    inst.hoverTime = param && param.time != null && param.point ? param.time : null;
    paintLegend(inst);
  });
  return inst;
}

function paintLegend(inst) {
  const el = inst.legend;
  if (!el) return;
  const bars = inst.bars;
  if (!bars.length) { el.innerHTML = ""; return; }
  let i = bars.length - 1;
  if (inst.hoverTime != null) {
    const k = bars.findIndex((b) => b.time === inst.hoverTime);
    if (k >= 0) i = k;
  }
  const b = bars[i];
  const up = b.c >= b.o;
  const col = up ? UP : DOWN;
  const chg = b.o ? ((b.c - b.o) / b.o) * 100 : 0;
  const maTxt = MA_DEFS.map(([n, color], k) => {
    const arr = inst.maData[k] || [];
    const hit = arr.find((x) => x.time === b.time);
    return `<span style="color:${color}">MA${n} ${hit ? fmtPrice(hit.value) : "—"}</span>`;
  }).join(" ");
  let macdTxt = "";
  if (inst.macd) {
    const d = inst.macd.dif[i], s = inst.macd.dea[i], h = inst.macd.hist[i];
    macdTxt = `<div class="tvl-row"><span style="color:#f0c36a">DIF ${fmtMacd(d && d.value)}</span> <span style="color:#7eb6ff">DEA ${fmtMacd(s && s.value)}</span> <span style="color:${h && h.value >= 0 ? UP : DOWN}">MACD ${fmtMacd(h && h.value)}</span></div>`;
  }
  el.innerHTML = `<div class="tvl-row tvl-time">${bjFull(b.time)} (UTC+8)</div>
    <div class="tvl-row">开 <b style="color:${col}">${fmtPrice(b.o)}</b> 高 <b style="color:${col}">${fmtPrice(b.h)}</b> 低 <b style="color:${col}">${fmtPrice(b.l)}</b> 收 <b style="color:${col}">${fmtPrice(b.c)}</b> <span style="color:${col}">${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%</span></div>
    <div class="tvl-row">量 ${fmtVol(b.vol)} &nbsp; ${maTxt}</div>${macdTxt}`;
}

/**
 * 用 Lightweight Charts 画 K 线。
 * opts: { key, lines:[{price,color,dash,alpha,fit,label}], bands:[{lo,hi,label,fill,stroke,fit}],
 *         markers:[{i,side,label}], box:{i,hi,lo} }
 */
export function tvKline(container, bars, opts = {}) {
  if (!container) return;
  let inst = instances.get(container);
  if (!inst) {
    inst = createInstance(container);
    instances.set(container, inst);
  }
  const theme = document.documentElement.dataset.theme || "dark";
  if (theme !== inst.theme) {
    inst.theme = theme;
    inst.chart.applyOptions(chartOptions());
  }

  const data = normalize(bars);
  const key = opts.key || "";
  const resetView = key !== inst.key || !inst.bars.length;
  inst.key = key;

  const prev = inst.bars;
  inst.bars = data;

  // 价格线：持仓开仓/止损/止盈、计划止损/止盈
  for (const pl of inst.priceLines) {
    try { inst.candles.removePriceLine(pl); } catch (e) { /* 已移除 */ }
  }
  inst.priceLines = [];
  inst.fitPrices = [];
  for (const line of opts.lines || []) {
    const price = Number(line.price);
    if (line.price == null || !Number.isFinite(price)) continue;
    const dashed = Array.isArray(line.dash) ? line.dash.length > 0 : !!line.dash;
    inst.priceLines.push(inst.candles.createPriceLine({
      price,
      color: withAlpha(line.color, line.alpha),
      lineWidth: line.width || 1,
      lineStyle: dashed ? LineStyle.Dashed : LineStyle.Solid,
      axisLabelVisible: true,
      title: line.label || "",
    }));
    if (line.fit) inst.fitPrices.push(price);
  }
  const bands = [];
  for (const band of opts.bands || []) {
    if (band.lo == null || band.hi == null) continue;
    bands.push(band);
    if (band.fit) inst.fitPrices.push(Number(band.lo), Number(band.hi));
  }
  let box = null;
  if (opts.box && data.length && opts.box.i != null && opts.box.i >= 0 && opts.box.i < data.length) {
    box = { from: data[opts.box.i].time, to: data[data.length - 1].time, hi: opts.box.hi, lo: opts.box.lo };
  }
  inst.zones.setData(bands, box);

  const candles = data.map((b) => ({ time: b.time, open: b.o, high: b.h, low: b.l, close: b.c }));
  const vols = data.map((b) => ({ time: b.time, value: b.vol, color: b.c >= b.o ? UP_SOFT : DOWN_SOFT }));
  inst.maData = MA_DEFS.map(([n]) => sma(data, n));
  inst.macd = macdCalc(data);

  // 实时滚动只改最后一根时用 update，避免整图重设导致视野跳动。
  const tailOnly = !resetView && prev.length && data.length >= prev.length && data.length - prev.length <= 1
    && prev.length >= 2 && data[0].time === prev[0].time && data[prev.length - 2].time === prev[prev.length - 2].time;
  if (tailOnly) {
    for (let i = prev.length - 1; i < data.length; i++) {
      inst.candles.update(candles[i]);
      inst.vol.update(vols[i]);
    }
    inst.mas.forEach((s, k) => s.setData(inst.maData[k]));
    inst.macdHist.setData(inst.macd.hist);
    inst.dif.setData(inst.macd.dif);
    inst.dea.setData(inst.macd.dea);
  } else {
    inst.candles.setData(candles);
    inst.vol.setData(vols);
    inst.mas.forEach((s, k) => s.setData(inst.maData[k]));
    inst.macdHist.setData(inst.macd.hist);
    inst.dif.setData(inst.macd.dif);
    inst.dea.setData(inst.macd.dea);
  }

  if (data.length) {
    const pf = priceFormatFor(data[data.length - 1].c);
    inst.candles.applyOptions({ priceFormat: pf });
  }

  // B/S 标记
  const mk = [];
  for (const m of opts.markers || []) {
    if (m.i == null || m.i < 0 || m.i >= data.length) continue;
    const buy = m.side === "buy";
    mk.push({
      time: data[m.i].time,
      position: buy ? "belowBar" : "aboveBar",
      color: buy ? UP : DOWN,
      shape: buy ? "arrowUp" : "arrowDown",
      text: (buy ? "B" : "S") + (m.label ? " ☆" : ""),
    });
  }
  mk.sort((a, b) => a.time - b.time);
  inst.markers.setMarkers(mk);

  if (resetView && data.length) {
    inst.chart.timeScale().fitContent();
  }
  paintLegend(inst);
}
