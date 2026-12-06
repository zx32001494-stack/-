export function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function moneyDigits(v, d) {
  const a = Math.abs(Number(v) || 0);
  let digits = d;
  if (d === 0 && a > 0 && a < 100000) digits = a < 1 ? 4 : 2;
  if (a > 0 && a < 1) digits = Math.max(digits, 4);
  while (a > 0 && Number(a.toFixed(digits)) === 0 && digits < 8) digits += 1;
  return digits;
}

export function num(n, d = 2) {
  if (n == null || Number.isNaN(Number(n))) return "—";
  const v = Number(n);
  const digits = moneyDigits(v, d);
  return v.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function u(n, d = 2) {
  if (n == null || Number.isNaN(Number(n))) return "—";
  const v = Number(n);
  return (v > 0 ? "+" : "") + num(v, d);
}

export function pct(n, d = 2) {
  if (n == null || Number.isNaN(Number(n))) return "—";
  const v = Number(n) * 100;
  return (v > 0 ? "+" : "") + v.toFixed(d) + "%";
}

export function pf(n, closed = 1) {
  if (!closed) return "—";
  if (n == null) return "∞";
  return Number(n).toFixed(2);
}

export function px(p) {
  if (p == null || Number.isNaN(Number(p))) return "—";
  const a = Math.abs(p);
  if (a >= 1000) return Number(p).toLocaleString("en-US", { maximumFractionDigits: 1, minimumFractionDigits: 1 });
  if (a >= 100) return Number(p).toLocaleString("en-US", { maximumFractionDigits: 2, minimumFractionDigits: 2 });
  if (a >= 1) return Number(p).toLocaleString("en-US", { maximumFractionDigits: 4, minimumFractionDigits: 4 });
  return Number(p).toLocaleString("en-US", { maximumFractionDigits: 6, minimumFractionDigits: 6 });
}

export function compactUsd(n) {
  if (n == null) return "—";
  const a = Math.abs(n);
  if (a >= 1e9) return "$" + (n / 1e9).toFixed(2) + "B";
  if (a >= 1e6) return "$" + (n / 1e6).toFixed(2) + "M";
  if (a >= 1e3) return "$" + (n / 1e3).toFixed(1) + "K";
  return "$" + num(n, 2);
}

export function cls(n) {
  return Number(n) > 0 ? "up" : Number(n) < 0 ? "dn" : "";
}

export function sideLabel(side, long = "多", short = "空") {
  return side === "long" ? long : short;
}

export function clock() {
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Shanghai",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(new Date());
}

export function odo(el, text) {
  if (!el) return;
  const s = String(text);
  if (el.dataset.v === s) return;
  el.dataset.v = s;
  el.innerHTML = [...s].map((ch) => {
    if (/\d/.test(ch)) {
      return `<span class="od"><span class="odc" style="transform:translateY(-${ch}em)">${"0123456789".split("").join("<br>")}</span></span>`;
    }
    return `<span class="ods">${esc(ch)}</span>`;
  }).join("");
}

export function pill(side) {
  const long = side === "long";
  return `<span class="pill ${long ? "long" : "short"}">${long ? "多" : "空"}</span>`;
}
