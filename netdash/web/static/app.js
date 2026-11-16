"use strict";
// Every value that comes from the network (device names, hostnames,
// policy names) is written as text, never as HTML.

const SVG_NS = "http://www.w3.org/2000/svg";
const HOUR = 3600 * 1000;
const byId = (id) => document.getElementById(id);

function build(node, attrs, children) {
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value !== null && value !== undefined && value !== false) node.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}
const el = (tag, attrs, ...children) => build(document.createElement(tag), attrs, children);
const svg = (tag, attrs, ...children) => build(document.createElementNS(SVG_NS, tag), attrs, children);

// ---- formatting ----
function bytes(n) {
  if (!n) return "0";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1000 && i < units.length - 1) { n /= 1000; i += 1; }
  return (n >= 100 || i === 0 ? n.toFixed(0) : n.toFixed(1).replace(".0", "")) + " " + units[i];
}
const two = (n) => String(n).padStart(2, "0");
const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
function clock(ms) { const d = new Date(ms); return two(d.getHours()) + ":" + two(d.getMinutes()); }
function day(ms) { const d = new Date(ms); return DAYS[d.getDay()] + " " + d.getDate() + " " + MONTHS[d.getMonth()]; }
function stamp(ms) { return ms ? day(ms) + ", " + clock(ms) : "never"; }
function duration(seconds) {
  if (!seconds) return "";
  const h = Math.floor(seconds / 3600), m = Math.round((seconds % 3600) / 60);
  return h ? h + " h " + m + " min" : (m || 1) + " min";
}
const total = (t) => t.down + t.up;
const split = (t) => bytes(t.down) + " down, " + bytes(t.up) + " up";

async function api(path, options) {
  const reply = await fetch(path, options);
  if (!reply.ok) throw new Error(path + " answered " + reply.status);
  return reply.json();
}

// ---- tooltip ----
const tip = byId("tip");
function showTip(event, title, lines) {
  tip.replaceChildren(el("b", null, title), ...lines.map((line) => el("div", null, line)));
  tip.hidden = false;
  const box = tip.getBoundingClientRect();
  const x = Math.min(event.clientX + 14, window.innerWidth - box.width - 8);
  const y = event.clientY - box.height - 12;
  tip.style.left = Math.max(8, x) + "px";
  tip.style.top = (y < 8 ? event.clientY + 16 : y) + "px";
}
function hideTip() { tip.hidden = true; }
function withTip(node, title, lines) {
  node.addEventListener("mousemove", (event) => showTip(event, title, lines));
  node.addEventListener("mouseleave", hideTip);
  return node;
}

// ---- charts ----
function niceCeiling(value) {
  if (value <= 0) return 1;
  const power = Math.pow(10, Math.floor(Math.log10(value)));
  for (const step of [1, 2, 5, 10]) if (value <= step * power) return step * power;
  return 10 * power;
}

function legend(showNoData) {
  return el("div", { class: "legend" },
    el("span", null, el("i", { class: "swatch down" }), "Download"),
    el("span", null, el("i", { class: "swatch up" }), "Upload"),
    showNoData && el("span", null, el("i", { class: "swatch nodata" }), "No data"));
}

// One bar per hour for the last 7 days: download below, upload stacked on top.
function timeline(hours) {
  const step = 6, barWidth = 4, left = 58, top = 8, height = 150, bottom = 22;
  const width = hours.length * step;
  const ceiling = niceCeiling(Math.max(...hours.map(total)));
  const chart = svg("svg", { class: "timeline", viewBox: "0 0 " + (left + width + 4) + " " + (top + height + bottom),
                             role: "img", "aria-label": "Traffic per hour over the last 7 days" });
  for (const fraction of [0.5, 1]) {
    const y = top + height * (1 - fraction);
    chart.append(svg("line", { class: "grid-line", x1: left, x2: left + width, y1: y, y2: y }),
                 svg("text", { x: left - 8, y: y + 4, "text-anchor": "end" }, bytes(ceiling * fraction)));
  }
  hours.forEach((hour, i) => {
    const x = left + i * step + 1;
    const date = new Date(hour.t);
    if (date.getHours() === 0) {
      chart.append(svg("line", { class: "grid-line", x1: x - 1, x2: x - 1, y1: top, y2: top + height }),
                   svg("text", { x: x + 2, y: top + height + 15 }, DAYS[date.getDay()] + " " + date.getDate()));
    }
    const title = day(hour.t) + ", " + clock(hour.t) + " to " + clock(hour.t + HOUR);
    let lines;
    if (!hour.known) {
      chart.append(svg("rect", { class: "nodata", x: x, y: top, width: barWidth, height: height }));
      lines = ["No data for this hour"];
    } else {
      const scale = (value) => (value ? Math.max(1, value / ceiling * height) : 0);
      const down = scale(hour.down), up = scale(hour.up);
      const gap = down && up ? 1 : 0;
      if (down) chart.append(svg("rect", { class: "down", x: x, y: top + height - down, width: barWidth, height: down, rx: 1 }));
      if (up) chart.append(svg("rect", { class: "up", x: x, y: Math.max(top, top + height - down - gap - up), width: barWidth, height: up, rx: 1 }));
      lines = ["Download " + bytes(hour.down), "Upload " + bytes(hour.up)];
    }
    chart.append(withTip(svg("rect", { class: "hit", x: x - 1, y: top, width: step, height: height }), title, lines));
  });
  chart.append(svg("line", { class: "base-line", x1: left, x2: left + width, y1: top + height, y2: top + height }));
  return el("div", null, legend(hours.some((h) => !h.known)), chart);
}

// Rows of name, a download and upload bar, and the amount.
function barList(rows, nameOf) {
  if (!rows.length) return el("p", { class: "empty" }, "No traffic in this period.");
  const most = Math.max(...rows.map(total)) || 1;
  const list = el("div", { class: "bars" });
  // The page's content policy forbids style attributes, so the width is
  // set as a property.
  const segment = (kind, amount) => {
    const node = el("div", { class: "seg " + kind });
    node.style.width = (amount / most * 100) + "%";
    return node;
  };
  for (const row of rows) {
    const track = el("div", { class: "track" },
      row.down ? segment("down", row.down) : null, row.up ? segment("up", row.up) : null);
    list.append(el("div", { class: "name" }, nameOf(row)),
                withTip(track, "", ["Download " + bytes(row.down), "Upload " + bytes(row.up)]),
                el("div", { class: "amount" }, bytes(total(row))));
  }
  return list;
}

function tile(label, value, note) {
  return el("div", { class: "card tile" }, el("div", { class: "label" }, label),
            el("div", { class: "value" }, value), el("div", { class: "note" }, note));
}
function card(title, ...children) { return el("section", { class: "card" }, title && el("h3", null, title), ...children); }
function table(headers, rows) {
  return el("div", { class: "scroll" }, el("table", null,
    el("thead", null, el("tr", null, headers.map(([text, cls]) => el("th", { class: cls }, text)))),
    el("tbody", null, rows)));
}
const deviceLink = (mac, name) => el("a", { href: "#/device/" + encodeURIComponent(mac) }, name || mac);

// ---- views ----
async function overview() {
  const o = await api("/api/overview");
  return [
    el("h2", null, "Overview"),
    el("p", { class: "sub" }, "Totals cover closed hours. The hour in progress is not included."),
    el("div", { class: "grid tiles" },
      tile("Devices online", o.devices.online + " of " + o.devices.known, "known to the router"),
      tile("Last 24 hours", bytes(total(o.totals.day)), split(o.totals.day)),
      tile("Last 7 days", bytes(total(o.totals.week)), split(o.totals.week)),
      tile("Blocked, last 24 hours", String(o.blocked.other),
           "plus " + o.blocked.routine + " routine blocks")),
    card("Traffic per hour, last 7 days", timeline(o.timeline)),
    el("div", { class: "grid two" },
      card("Busiest devices, last 24 hours", legend(false),
           barList(o.top_devices, (d) => [deviceLink(d.mac, d.name), d.kind && el("small", null, d.kind)])),
      card("Busiest applications, last 24 hours", legend(false),
           barList(o.top_apps, (a) => [a.app, a.category && el("small", null, a.category)]))),
  ];
}

function linkOf(d) {
  if (d.link === "wired") return "Wired";
  return d.band ? "Wi-Fi " + d.band + " GHz" : "Wi-Fi";
}
function statusOf(d) {
  return [el("i", { class: "dot" + (d.online ? " on" : "") }), d.online ? "Online" : "Offline",
          !d.online && el("small", null, "last seen " + stamp(d.last_seen_ms))];
}

async function devices() {
  const rows = await api("/api/devices");
  return [
    el("h2", null, "Devices"),
    el("p", { class: "sub" }, rows.length + " devices known to the router, busiest of the week first."),
    card(null, table(
      [["Device"], ["Vendor"], ["Link"], ["Status"], ["Last 24 hours", "num"], ["Last 7 days", "num"]],
      rows.map((d) => el("tr", null,
        el("td", null, deviceLink(d.mac, d.name), el("small", null, d.kind || d.mac)),
        el("td", null, d.vendor || el("span", { class: "muted" }, "unknown")),
        el("td", null, linkOf(d)),
        el("td", null, statusOf(d)),
        el("td", { class: "num" }, bytes(total(d.day))),
        el("td", { class: "num" }, bytes(total(d.week))))))),
  ];
}

function flowTable(flows) {
  if (!flows.length) return el("p", { class: "empty" }, "Nothing was blocked apart from routine noise.");
  return table(
    [["When"], ["Device"], ["Direction"], ["Other side"], ["Country"], ["Protocol"], ["Rule"], ["Times", "num"]],
    flows.map((f) => el("tr", null,
      el("td", null, stamp(f.ts_ms)),
      el("td", null, f.device ? deviceLink(f.device_mac, f.device)
                              : [f.device_mac || "unknown", el("small", null, "not a listed device, usually the router")]),
      el("td", null, f.direction === "in" ? "Incoming" : f.direction === "out" ? "Outgoing" : "Local"),
      el("td", { class: "wrap" }, f.remote_host || f.remote_ip,
         el("small", null, (f.remote_host ? f.remote_ip + " " : "") + (f.remote_port ? "port " + f.remote_port : ""))),
      el("td", null, f.country || ""),
      el("td", null, [f.protocol, f.service && f.service !== "other" ? f.service : ""].filter(Boolean).join(", ")),
      el("td", null, f.policy),
      el("td", { class: "num" }, f.count))));
}

async function device(mac) {
  const reply = await fetch("/api/device?mac=" + encodeURIComponent(mac));
  if (reply.status === 404) return [el("h2", null, "Unknown device"), el("p", { class: "sub" }, "No device with this address is stored.")];
  if (!reply.ok) throw new Error("/api/device answered " + reply.status);
  const data = await reply.json(), d = data.device;
  return [
    el("h2", null, d.name || d.mac),
    el("div", { class: "facts" },
      el("span", null, statusOf(d)),
      d.kind && el("span", null, el("b", null, d.kind)),
      d.vendor && el("span", null, "Vendor ", el("b", null, d.vendor)),
      el("span", null, el("b", null, linkOf(d))),
      d.ip && el("span", null, "Address ", el("b", null, d.ip)),
      el("span", null, "MAC ", el("b", null, d.mac)),
      el("span", null, "First seen ", el("b", null, stamp(d.first_seen_ms)))),
    card("Traffic per hour, last 7 days", timeline(data.timeline)),
    card("Applications, last 7 days", data.apps.length ? table(
      [["Application"], ["Category"], ["Download", "num"], ["Upload", "num"], ["Active", "num"]],
      data.apps.map((a) => el("tr", null,
        el("td", null, a.app), el("td", null, a.category),
        el("td", { class: "num" }, bytes(a.down)), el("td", { class: "num" }, bytes(a.up)),
        el("td", { class: "num" }, duration(a.seconds))))) : el("p", { class: "empty" }, "No traffic in this period.")),
    card("Blocked, last 7 days",
      el("p", { class: "sub" }, data.blocked.routine + " routine blocks are folded away."),
      flowTable(data.blocked.other)),
  ];
}

async function blocked() {
  const b = await api("/api/blocked");
  return [
    el("h2", null, "Blocked traffic"),
    el("p", { class: "sub" }, "Last 7 days. Routine blocks are counted but not listed."),
    card("By rule", b.policies.length ? table([["Rule"], ["Flows", "num"], [""]],
      b.policies.map((p) => el("tr", null, el("td", null, p.policy), el("td", { class: "num" }, p.flows),
        el("td", { class: "muted" }, p.routine ? "routine, not listed below" : ""))))
      : el("p", { class: "empty" }, "Nothing was blocked.")),
    card("Blocked flows that are not routine", flowTable(b.other)),
  ];
}

// ---- sync state ----
const SOURCES = { devices: "Devices", app_usage: "App usage", flows: "Blocked traffic" };

async function refreshStatus() {
  const s = await api("/api/status");
  const times = Object.values(s.last_good);
  byId("sync-state").textContent = times.length
    ? "Last good sync " + stamp(Math.min(...times)) : "Not synced yet";
  const failed = Object.entries((s.last_sync || {}).report || {}).filter(([, r]) => !r.ok);
  const alert = byId("alert");
  alert.hidden = !failed.length;
  alert.replaceChildren(
    el("strong", null, "The last sync failed for: " + failed.map(([name]) => SOURCES[name] || name).join(", ")),
    ...failed.map(([name, r]) => el("p", null, (SOURCES[name] || name) + ": " + r.error
      + ". Showing data up to " + stamp(s.last_good[name]) + ".")));
}

async function render() {
  hideTip();
  const [, view, argument] = location.hash.split("/");
  const name = view === "devices" || view === "blocked" || view === "device" ? view : "overview";
  for (const link of document.querySelectorAll("nav a")) {
    link.classList.toggle("current", link.dataset.view === (name === "device" ? "devices" : name));
  }
  const main = byId("view");
  try {
    const parts = await { overview, devices, blocked, device: () => device(decodeURIComponent(argument || "")) }[name]();
    main.replaceChildren(...parts);
    await refreshStatus();
  } catch (error) {
    main.replaceChildren(el("h2", null, "The page could not load"), el("p", { class: "sub" }, String(error.message || error)));
  }
}

byId("sync-now").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  button.textContent = "Syncing ...";
  try {
    await api("/api/sync", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
  } catch (error) {
    byId("sync-state").textContent = "Sync could not start: " + error.message;
  }
  button.disabled = false;
  button.textContent = "Sync now";
  await render();
});
window.addEventListener("hashchange", render);
render();
