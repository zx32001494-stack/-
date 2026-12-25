(function () {
  var CFG = window.PK5_CONFIG || {};
  var snap = null;
  var activeSym = 'BTC';
  var activeCat = 'all';
  var chart = null;
  var candleSeries = null;
  var priceLines = [];
  function $(id) { return document.getElementById(id); }
  function fmtPx(v) {
    if (v === null || v === undefined || isNaN(v)) return '--';
    var n = Number(v);
    if (n >= 1000) return n.toFixed(2);
    if (n >= 10) return n.toFixed(3);
    if (n >= 1) return n.toFixed(4);
    return n.toFixed(5);
  }
  function fmtSign(v, d) {
    if (d === undefined) d = 2;
    var n = Number(v || 0);
    return (n >= 0 ? '+' : '') + n.toFixed(d);
  }
  function updateClock() {
    var now = new Date();
    var bj = new Date(now.getTime() + (now.getTimezoneOffset() + 480) * 60000);
    var pad = function (x) { return String(x).padStart(2, '0'); };
    $('clock').textContent = pad(bj.getHours()) + ':' + pad(bj.getMinutes()) + ':' + pad(bj.getSeconds());
  }
  setInterval(updateClock, 1000);
  updateClock();
  function initChart() {
    var box = $('klineBox');
    if (!box || !window.LightweightCharts) return;
    chart = LightweightCharts.createChart(box, {
      layout: { background: { color: 'rgba(3, 8, 20, 0.0)' }, textColor: '#9ab5d8', fontFamily: 'JetBrains Mono, monospace' },
      grid: { vertLines: { color: 'rgba(0, 240, 255, 0.06)' }, horzLines: { color: 'rgba(0, 240, 255, 0.06)' } },
      crosshair: { mode: 1 },
      rightPriceScale: { borderColor: 'rgba(0, 240, 255, 0.2)' },
      timeScale: { borderColor: 'rgba(0, 240, 255, 0.2)', timeVisible: true, secondsVisible: false },
    });
    candleSeries = chart.addSeries(LightweightCharts.CandlestickSeries, {
      upColor: '#00ff9d', downColor: '#ff3b6b', borderUpColor: '#00ff9d', borderDownColor: '#ff3b6b',
      wickUpColor: '#00ff9d', wickDownColor: '#ff3b6b',
    });
    window.addEventListener('resize', function () {
      if (chart && box) chart.applyOptions({ width: box.clientWidth, height: box.clientHeight });
    });
  }
  function clearLines() {
    if (!candleSeries) return;
    for (var i = 0; i < priceLines.length; i++) { try { candleSeries.removePriceLine(priceLines[i]); } catch (e) {} }
    priceLines = [];
  }
  function addLine(price, color, title, style) {
    if (!candleSeries || !price || isNaN(price)) return;
    priceLines.push(candleSeries.createPriceLine({ price: Number(price), color: color, lineWidth: 1, lineStyle: style === undefined ? 2 : style, axisLabelVisible: true, title: title }));
  }
  async function loadChart(sym) {
    activeSym = sym;
    var candles = [];
    var ev = ((snap && snap.watch) || []).find(function (w) { return w.symbol === sym; }) || {};
    var pos = ((snap && snap.open) || []).find(function (p) { return p.symbol === sym; }) || null;
    try {
      if (CFG.isLocal && CFG.candlesUrl) {
        var r = await fetch(CFG.candlesUrl + '?symbol=' + encodeURIComponent(sym) + '&t=' + Date.now());
        var j = await r.json();
        candles = j.candles || [];
        if (j.eval) ev = Object.assign({}, ev, j.eval);
        if (j.position) pos = j.position;
      } else {
        var url = CFG.okxPublic + '/api/v5/market/candles?instId=' + sym + '-USDT-SWAP&bar=5m&limit=96';
        var r2 = await fetch(url);
        var j2 = await r2.json();
        candles = (j2.data || []).map(function (c) { return { ts: Number(c[0]), o: Number(c[1]), h: Number(c[2]), l: Number(c[3]), c: Number(c[4]) }; }).reverse();
      }
    } catch (e) {}
    $('chartSym').textContent = sym;
    $('chartPrice').textContent = fmtPx(ev.price || (candles.length ? candles[candles.length - 1].c : 0));
    var chg = Number(ev.chg24h || 0);
    var chgEl = $('chartChg');
    chgEl.textContent = fmtSign(chg, 2) + '%';
    chgEl.className = 'chg-pill mono ' + (chg >= 0 ? 'pos' : 'neg');
    var regEl = $('chartReg');
    regEl.textContent = ev.regimeCn || '扫描中';
    regEl.className = 'reg-pill ' + (ev.regime || 'range');
    $('chartLev').textContent = (ev.maxLev || 50) + 'x 最高杠杆';
    $('cfDir').textContent = ev.d1h > 0 ? '多头 ↑' : (ev.d1h < 0 ? '空头 ↓' : '震荡 ↔');
    $('cfAdx').textContent = ev.adx5 !== undefined ? ev.adx5 : '--';
    $('cfAtr').textContent = (ev.atrPct !== undefined ? ev.atrPct : '--') + '%';
    $('cfVol').textContent = (ev.volRatio !== undefined ? ev.volRatio : '--') + 'x';
    $('cfBox').textContent = ev.boxHi ? (fmtPx(ev.boxLo) + ' ~ ' + fmtPx(ev.boxHi) + ' (' + ev.boxPos + '%)') : '--';
    $('cfNote').textContent = ev.note || '--';
    if (candleSeries && candles.length) {
      var data = candles.map(function (b) { return { time: Math.floor(b.ts / 1000) + 8 * 3600, open: b.o, high: b.h, low: b.l, close: b.c }; });
      candleSeries.setData(data);
      clearLines();
      if (ev.boxHi) addLine(ev.boxHi, 'rgba(251,191,36,0.75)', '箱体上沿', 2);
      if (ev.boxLo) addLine(ev.boxLo, 'rgba(251,191,36,0.75)', '箱体下沿', 2);
      if (ev.d1h > 0 && ev.hi10) addLine(ev.hi10, 'rgba(0,240,255,0.65)', '突破多线', 1);
      if (ev.d1h < 0 && ev.lo10) addLine(ev.lo10, 'rgba(255,59,107,0.65)', '跌破空线', 1);
      if (pos) {
        addLine(pos.entry, '#00f0ff', '开仓', 0);
        addLine(pos.sl, '#ff3b6b', pos.beArmed ? '保本止损' : '止损', 0);
        addLine(pos.tp, '#00ff9d', '止盈', 0);
      }
      chart.timeScale().fitContent();
    }
    renderWatch();
  }
  function renderWatch() {
    var list = $('watchList');
    if (!snap || !snap.watch) return;
    var rows = snap.watch.filter(function (w) { return activeCat === 'all' || w.category === activeCat; });
    list.innerHTML = rows.map(function (w) {
      var act = w.symbol === activeSym ? ' active' : '';
      var chgCls = w.chg24h >= 0 ? 'pos' : 'neg';
      var posLeft = Math.max(0, Math.min(92, Number(w.boxPos || 50)));
      return '<div class="wcard' + act + '" data-sym="' + w.symbol + '">' +
        '<div><div class="w-top"><span class="w-sym">' + w.symbol + '</span>' +
        '<span class="w-cat">' + (w.category === 'crypto' ? '主流币' : '美股') + '</span>' +
        '<span class="reg-pill ' + w.regime + '">' + w.regimeCn + '</span></div>' +
        '<div class="w-note">' + (w.note || '监听中') + ' · 量比 ' + w.volRatio + 'x · ' + w.maxLev + 'x</div>' +
        '<div class="box-bar" title="3H震荡箱体位置 ' + w.boxPos + '%"><div class="box-fill" style="left:' + posLeft + '%"></div></div></div>' +
        '<div><div class="w-px">' + fmtPx(w.price) + '</div>' +
        '<div class="w-px ' + chgCls + '" style="font-size:11.5px">' + fmtSign(w.chg24h, 2) + '%</div></div></div>';
    }).join('');
    list.querySelectorAll('.wcard').forEach(function (el) {
      el.addEventListener('click', function () { loadChart(el.dataset.sym); });
    });
  }
  function render() {
    if (!snap) return;
    var acc = snap.account || {};
    var rt = snap.runtime || {};
    $('liveDot').className = 'pulse-dot' + (rt.error ? ' err' : '');
    $('liveLabel').textContent = rt.error ? '重连中' : (CFG.isLocal ? '本机实时直连' : '云端快照同步');
    $('cyclePill').textContent = 'SCAN #' + (rt.cycle || 0);
    $('snapTime').textContent = '最新快照: ' + (snap.generatedAt || '--');
    $('kpiEquity').textContent = Number(acc.equity || 100).toFixed(2) + ' U';
    var netEl = $('kpiNet');
    netEl.textContent = '净收益 ' + fmtSign(acc.netPnl, 2) + ' U (' + fmtSign(acc.netPct, 2) + '%)';
    netEl.className = 'kpi-s mono ' + ((acc.netPnl || 0) >= 0 ? 'pos' : 'neg');
    var rEl = $('kpiRealized');
    rEl.textContent = fmtSign(acc.realized, 2) + ' U';
    rEl.className = 'kpi-v mono ' + ((acc.realized || 0) >= 0 ? 'pos' : 'neg');
    $('kpiFloat').textContent = '浮盈 ' + fmtSign(acc.floating, 2) + ' U · 手续费 ' + Number(acc.fees || 0).toFixed(2) + ' U';
    $('kpiWr').textContent = Number(acc.winRate || 0).toFixed(1) + '%';
    $('kpiWl').textContent = (acc.wins || 0) + ' 胜 / ' + (acc.losses || 0) + ' 负 · 持仓 ' + (acc.openCount || 0) + '/' + (acc.maxOpen || 3);
    $('kpiDd').textContent = Number(acc.maxDdPct || 0).toFixed(2) + '%';
    var rs = snap.regimeSummary || {};
    var cnt = rs.counts || {};
    $('regimeDom').textContent = rs.dominant || '扫描中';
    $('cntUp').textContent = cnt.uptrend || 0;
    $('cntDn').textContent = cnt.downtrend || 0;
    $('cntRng').textContent = cnt.range || 0;
    if (snap.backtest && snap.backtest.OOS) {
      var o = snap.backtest.OOS, i = snap.backtest.IS, v = snap.backtest.VAL;
      $('btMini').textContent = 'OOS(' + o.window + '): ' + fmtSign(o.net, 2) + 'U · ' + o.trades + '笔 · 胜率' + o.winRate + '% · 回撤' + o.dd + '% · 均持' + o.avgHoldMin + 'm';
      $('btSub').textContent = 'IS ' + fmtSign(i.net, 2) + 'U (' + i.winRate + '%, DD ' + i.dd + '%) · VAL ' + fmtSign(v.net, 2) + 'U (' + v.winRate + '%, DD ' + v.dd + '%) · 0.12%压力 ' + fmtSign(o.netStress12, 2) + 'U';
    }
    renderWatch();
    var open = snap.open || [];
    $('openMeta').textContent = open.length + ' / ' + (acc.maxOpen || 3) + ' 槽位';
    var nowMs = Date.now();
    $('openBody').innerHTML = open.length ? open.map(function (p) {
      var leftMin = Math.max(0, Math.round(((p.deadlineMs || nowMs) - nowMs) / 60000));
      var cls = (p.upl || 0) >= 0 ? 'pos' : 'neg';
      return '<tr><td><b>' + p.symbol + '</b></td>' +
        '<td class="' + (p.side === 'long' ? 'pos' : 'neg') + '">' + (p.side === 'long' ? '做多' : '做空') + ' ' + p.leverage + 'x</td>' +
        '<td>' + fmtPx(p.entry) + ' / ' + fmtPx(p.mark) + '</td>' +
        '<td>' + fmtPx(p.sl) + ' / ' + fmtPx(p.tp) + '</td>' +
        '<td>' + Number(p.notional || 0).toFixed(0) + 'U / ' + Number(p.margin || 0).toFixed(1) + 'U</td>' +
        '<td class="' + cls + '">' + fmtSign(p.upl, 2) + 'U (' + fmtSign(p.roe, 1) + '%)</td>' +
        '<td>' + leftMin + 'm</td></tr>';
    }).join('') : '<tr><td colspan="7" class="empty">当前空仓 · 全自动监听主流放量突破信号中</td></tr>';
    var closed = snap.closed || [];
    $('closedMeta').textContent = closed.length + ' 笔';
    $('closedBody').innerHTML = closed.length ? closed.slice(0, 30).map(function (c) {
      var cls = (c.net || 0) >= 0 ? 'pos' : 'neg';
      return '<tr><td>' + (c.closedAt || '').slice(5, 16) + '</td><td><b>' + c.symbol + '</b></td>' +
        '<td class="' + (c.side === 'long' ? 'pos' : 'neg') + '">' + (c.side === 'long' ? '多' : '空') + ' ' + c.leverage + 'x</td>' +
        '<td>' + fmtPx(c.entry) + ' / ' + fmtPx(c.exit) + '</td><td>' + c.holdMin + 'm</td>' +
        '<td class="' + cls + '">' + fmtSign(c.net, 2) + 'U</td><td>' + c.reason + '</td></tr>';
    }).join('') : '<tr><td colspan="7" class="empty">暂无平仓记录</td></tr>';
    $('logStream').innerHTML = (snap.logs || []).slice(0, 25).map(function (l) {
      return '<div class="log-line"><span class="log-t">[' + l.t + ']</span><span>' + l.msg + '</span></div>';
    }).join('');
  }
  async function poll() {
    try {
      var sep = CFG.snapshotUrl.indexOf('?') >= 0 ? '&' : '?';
      var r = await fetch(CFG.snapshotUrl + sep + 't=' + Date.now(), { cache: 'no-store' });
      if (r.ok) { snap = await r.json(); render(); await loadChart(activeSym); }
    } catch (e) {
      $('liveDot').className = 'pulse-dot err';
      $('liveLabel').textContent = '等待连接';
    }
  }
  document.querySelectorAll('.ftab').forEach(function (btn) {
    btn.addEventListener('click', function () {
      document.querySelectorAll('.ftab').forEach(function (b) { b.classList.remove('active'); });
      btn.classList.add('active');
      activeCat = btn.dataset.cat;
      renderWatch();
    });
  });
  initChart();
  poll();
  setInterval(poll, CFG.pollMs || 5000);
})();