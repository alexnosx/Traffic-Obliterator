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
// The same format as OpenWrt's own pages, so the numbers can be compared.
function routerBytes(n) {
  const units = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"];
  let i = 0;
  while (n > 1024 && i < units.length - 1) { n /= 1024; i += 1; }
  return (i ? n.toFixed(2) : n) + " " + units[i];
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
const split = (t, format = bytes) => format(t.down) + " down, " + format(t.up) + " up";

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
  const most = Math.max(...hours.map(total));
  const ceiling = niceCeiling(most);
  const chart = svg("svg", { class: "timeline", viewBox: "0 0 " + (left + width + 4) + " " + (top + height + bottom),
                             role: "img", "aria-label": "Traffic per hour over the last 7 days" });
  for (const fraction of [0.5, 1]) {
    const y = top + height * (1 - fraction);
    chart.append(svg("line", { class: "grid-line", x1: left, x2: left + width, y1: y, y2: y }),
                 most > 0 && svg("text", { x: left - 8, y: y + 4, "text-anchor": "end" }, bytes(ceiling * fraction)));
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

// Hours with data decide what an empty or small total means: none read
// is "No data", never zero.
const emptyText = (known, of) => (!known ? "No data for this period."
  : known < of ? "No traffic in the " + known + " of " + of + " hours with data."
  : "No traffic in this period.");
const partOf = (known, of) => (known && known < of ? "from " + known + " of " + of + " hours with data" : "");

// Rows of name, a download and upload bar, and the amount.
function barList(rows, nameOf, known, of) {
  if (!rows.length) return el("p", { class: "empty" }, emptyText(known, of));
  return [barRows(rows, nameOf), partOf(known, of) && el("p", { class: "sub" }, "Ranked " + partOf(known, of) + ".")];
}
function barRows(rows, nameOf) {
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

function tile(label, value, ...notes) {
  return el("div", { class: "card tile" }, el("div", { class: "label" }, label),
            el("div", { class: "value" }, value),
            notes.filter(Boolean).map((note) => el("div", { class: "note" }, note)));
}
function trafficTile(label, totals, known, of) {
  if (!known) return tile(label, "No data", "No hour in this period was read from the router.");
  return tile(label, bytes(total(totals)), split(totals), partOf(known, of));
}
function card(title, ...children) { return el("section", { class: "card" }, title && el("h3", null, title), ...children); }
function table(headers, rows) {
  return el("div", { class: "scroll" }, el("table", null,
    el("thead", null, el("tr", null, headers.map(([text, cls]) => el("th", { class: cls }, text)))),
    el("tbody", null, rows)));
}
const deviceLink = (mac, name) => el("a", { href: "#/device/" + encodeURIComponent(mac) }, name || mac);

// ---- flags ----
const SEVERITY = { high: "High", medium: "Medium", low: "Low" };
function analysisResult(result) {
  const answer = result.answer;
  const list = (title, items) => items.length && el("div", null,
    el("strong", null, title), el("ul", null, items.map((item) => el("li", null, item))));
  const cited = (items) => items.map((item) => [item.text,
    el("small", null, "Evidence: " + item.evidence.join(", "))]);
  return [el("p", null, answer.summary),
    list("Observations", cited(answer.observations)),
    list("Possible explanations", cited(answer.possible_explanations)),
    list("Unknowns", answer.unknowns), list("What to check", answer.next_checks),
    el("details", null, el("summary", null, "Case evidence"),
      el("pre", null, JSON.stringify(result.evidence, null, 2))),
    el("small", null, result.model + ", prompt version " + result.prompt_version)];
}

function flagAnalysis(flagId) {
  const button = el("button", { type: "button" }, "Analyze");
  const status = el("small", { role: "status" });
  const output = el("div");
  button.addEventListener("click", async () => {
    button.disabled = true;
    status.textContent = "Analyzing with local Ollama…";
    try {
      const reply = await fetch("/api/analyze", { method: "POST",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ flag_id: flagId }) });
      const result = await reply.json();
      if (!reply.ok) throw new Error(result.error || "Flag analysis failed.");
      output.replaceChildren(...analysisResult(result));
      status.textContent = "Analysis ready.";
      button.hidden = true;
    } catch (error) {
      status.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
  return el("div", { class: "flag-analysis" }, button, status, output);
}

function flagList(flags, analysisModel) {
  return el("ul", { class: "flags" }, flags.map((f) => el("li", null,
    el("span", { class: "sev " + f.severity }, el("i", { class: "dot" }), SEVERITY[f.severity] || f.severity),
    el("div", null,
      el("b", null, f.title),
      // An upload spike is about a whole day, already named in its title.
      el("small", null, [f.detail, f.rule !== "upload_spike" && stamp(f.event_ms)].filter(Boolean).join(". "),
         f.device ? [" ", deviceLink(f.mac, "Open device")] : null),
      analysisModel && flagAnalysis(f.flag_id)))));
}
// The report the Overview shows is marked seen only once it is on
// screen: in a visible tab, painted, and not replaced by another view.
let renderCount = 0;
function whenVisible() {
  if (!document.hidden) return Promise.resolve();
  return new Promise((resolve) => document.addEventListener("visibilitychange", function wait() {
    if (!document.hidden) {
      document.removeEventListener("visibilitychange", wait);
      resolve();
    }
  }));
}
async function markSeen(receipt, token) {
  await whenVisible();
  await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  if (token !== renderCount) return;
  // If this fails, the same report simply shows again next time.
  await api("/api/report/seen", { method: "POST", headers: { "Content-Type": "application/json" },
                                  body: JSON.stringify({ receipt }) }).catch(() => null);
}

function sinceCard(r) {
  return card(r.since_ms === null ? "First report" : "Since you last looked, " + stamp(r.since_ms),
    r.new.length ? flagList(r.new, r.analysis_model) : el("p", { class: "empty" }, "Nothing new."),
    el("p", { class: "sub" }, el("a", { href: "#/report" }, "All flags and a summary per device")));
}

// ---- views ----
async function overview() {
  const [o, r] = await Promise.all([api("/api/overview"), api("/api/report")]);
  return Object.assign([
    el("h2", null, "Overview"),
    el("p", { class: "sub" }, "Traffic covers closed hours, not the hour in progress. Blocked counts run up to now."),
    sinceCard(r),
    el("div", { class: "grid tiles" },
      tile("Devices online", o.devices.online + " of " + o.devices.known, "known to the router"),
      trafficTile("Last 24 hours", o.totals.day, o.coverage.day, 24),
      trafficTile("Last 7 days", o.totals.week, o.coverage.week, 168),
      tile("Blocked, last 24 hours", String(o.blocked.other),
           "plus " + o.blocked.routine + " routine blocks")),
    card("Traffic per hour, last 7 days", timeline(o.timeline)),
    el("div", { class: "grid two" },
      card("Busiest devices, last 24 hours", legend(false),
           barList(o.top_devices, (d) => [deviceLink(d.mac, d.name), d.kind && el("small", null, d.kind)],
                   o.coverage.day, 24)),
      card("Busiest applications, last 24 hours", legend(false),
           barList(o.top_apps, (a) => [a.app, a.category && el("small", null, a.category)],
                   o.coverage.day, 24))),
  ], { receipt: r.receipt });
}

async function report() {
  const r = await api("/api/report");
  const partial = partOf(r.coverage.day, 24);
  return [
    el("h2", null, "Report"),
    el("p", { class: "sub" }, "New applications and upload spikes are flagged only after a device has 7 full days of history."),
    card("Flags, last 7 days",
      r.recent.length ? flagList(r.recent, r.analysis_model) : el("p", { class: "empty" }, "No flags in the last 7 days.")),
    card("Devices, last 24 hours",
      partial && el("p", { class: "sub" }, "Based on " + partial.replace("from ", "") + "."),
      r.summaries.length
        ? el("ul", { class: "summaries" }, r.summaries.map((s) => el("li", null, s.text, " ", deviceLink(s.mac, "Details"))))
        : el("p", { class: "empty" }, emptyText(r.coverage.day, 24))),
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
  const data = await api("/api/devices"), rows = data.devices, known = data.coverage;
  const amount = (traffic, hours) => (hours ? bytes(total(traffic)) : "No data");
  const notes = [["Last 24 hours", known.day, 24], ["Last 7 days", known.week, 168]]
    .filter(([, hours, of]) => hours && hours < of)
    .map(([label, hours, of]) => label + " totals are " + partOf(hours, of) + ".");
  return [
    el("h2", null, "Devices"),
    el("p", { class: "sub" }, rows.length + " devices known to the router, busiest of the week first. ",
       notes.join(" ")),
    card(null, table(
      [["Device"], ["Vendor"], ["Link"], ["Status"], ["Last 24 hours", "num"], ["Last 7 days", "num"]],
      rows.map((d) => el("tr", null,
        el("td", null, deviceLink(d.mac, d.name), el("small", null, d.kind || d.mac)),
        el("td", null, d.vendor || el("span", { class: "muted" }, "unknown")),
        el("td", null, linkOf(d)),
        el("td", null, statusOf(d)),
        el("td", { class: "num" }, amount(d.day, known.day)),
        el("td", { class: "num" }, amount(d.week, known.week)))))),
  ];
}

function trafficTypes(types) {
  const line = (t) => t.type + " " + routerBytes(total(t));
  if (types.length <= 3) return types.map(line).join(", ");
  return el("details", null,
    el("summary", null, types.slice(0, 3).map(line).join(", ") + " and " + (types.length - 3) + " more"),
    el("ul", null, types.map((t) => el("li", null, t.type + ": " + split(t, routerBytes)))));
}

// IPv6 devices keep changing address, and the router counts each one.
function addresses(name, ips) {
  const ipv4 = ips.filter((ip) => !ip.includes(":"));
  const shown = ipv4.length ? ipv4 : ips.slice(0, 1);
  const hidden = ips.length - shown.length; // always IPv6
  const line = el("span", null, shown.join(", ") + (hidden ? " + " + hidden + " IPv6" : ""));
  const copy = el("button", { type: "button", class: "copy", "aria-label": "Copy" },
    svg("svg", { viewBox: "0 0 24 24" },
      svg("rect", { x: 9, y: 9, width: 12, height: 12, rx: 2 }),
      svg("path", { d: "M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" })));
  copy.addEventListener("click", () => navigator.clipboard.writeText([name, ...ips].filter(Boolean).join("\n")));
  return el("small", null, hidden ? withTip(line, "Addresses", ips) : line, copy);
}

async function deviceTraffic() {
  const reply = await fetch("/api/device-traffic");
  if (reply.status === 404) return []; // this router family has no traffic totals
  if (!reply.ok) throw new Error("/api/device-traffic answered " + reply.status);
  const data = await reply.json();
  const all = data.devices.reduce((sum, d) => ({ down: sum.down + d.down, up: sum.up + d.up }), { down: 0, up: 0 });
  const [y, m, d] = data.period_start.split("-").map(Number);
  const since = d ? "since " + d + " " + MONTHS[m - 1] + " " + y : "in the router's current counting period";
  return [
    el("h2", null, "Traffic per device"),
    el("p", { class: "sub" }, "Totals counted by the router " + since
      + ". Types come from port numbers, so HTTPS can be any website or app."),
    data.last_good_ms ? el("p", { class: "sub" }, "Last successful read " + stamp(data.last_good_ms)) : null,
    data.devices.length ? card("All devices: " + split(all, routerBytes), table(
      [["Device"], ["Download", "num"], ["Upload", "num"], ["Total", "num"], ["By type"]],
      data.devices.map((row) => el("tr", null,
        el("td", null, row.name || row.mac || "Not matched to a device", addresses(row.name, row.ips)),
        el("td", { class: "num" }, routerBytes(row.down)), el("td", { class: "num" }, routerBytes(row.up)),
        el("td", { class: "num" }, routerBytes(total(row))), el("td", { class: "wrap" }, trafficTypes(row.types))))))
      : el("p", { class: "empty" }, data.last_good_ms === null
        ? "Waiting for the first successful traffic read." : "No traffic in the last read."),
  ].filter(Boolean);
}

// Opens a public lookup site. The address leaves this computer only on a click.
function lookup(ip) {
  return el("a", { class: "lookup", href: "https://ipinfo.io/" + ip, target: "_blank",
    rel: "noopener noreferrer", "aria-label": "Look up " + ip },
    svg("svg", { viewBox: "0 0 24 24" },
      svg("rect", { x: 3, y: 3, width: 18, height: 18, rx: 2 }),
      svg("path", { d: "M9.1 9a3 3 0 0 1 5.8 1c0 2-2.9 2.5-2.9 4M12 17.5h.01" })));
}

async function connections() {
  const reply = await fetch("/api/connections");
  if (reply.status === 404) return []; // this router family does not list them
  if (!reply.ok) throw new Error("/api/connections answered " + reply.status);
  const data = await reply.json();
  const counted = (n) => (n === null ? "Not counted" : routerBytes(n));
  return [
    el("h2", null, "Current connections"),
    el("p", { class: "sub" }, "Connections from each device to the internet, open at the last read. "
      + "Data is download and upload together."),
    data.last_good_ms ? el("p", { class: "sub" }, "Last successful read " + stamp(data.last_good_ms)) : null,
    ...data.devices.map((device) => el("details", { class: "card" },
      el("summary", null, el("b", null, device.device), " " + counted(device.bytes)),
      table([["Remote address"], ["Port"], ["Data, both ways", "num"]],
        device.connections.map((c) => el("tr", null,
          el("td", { class: "wrap" }, c.remote_ip, lookup(c.remote_ip)), el("td", null, c.protocol + (c.port ? " " + c.port : "")),
          el("td", { class: "num" }, counted(c.bytes))))))),
    !data.devices.length && el("p", { class: "empty" }, data.last_good_ms === null
        ? "Waiting for the first successful connection read." : "No connections in the last read."),
  ].filter(Boolean);
}

function recordingState(data) {
  if (data.error) return data.error;
  if (!data.on) {
    return (data.exporter_running ? "Recording is off, but softflowd is still running on the router. "
      : "Recording is off. Start recording also starts softflowd on the router, and Stop recording stops it. ")
      + "Flow offloading must be off, or large transfers are missed.";
  }
  return data.last_packet_ms ? "Recording. Last data from the router " + stamp(data.last_packet_ms) + "."
    : "Recording. Waiting for data from the router, which can take a minute or two.";
}

// A button that sends one request, then shows the page again.
function actionButton(text, path, body, question) {
  const button = el("button", { type: "button" }, text);
  button.addEventListener("click", async () => {
    if (question && !window.confirm(question)) return;
    button.disabled = true;
    try {
      const reply = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body) });
      if (!reply.ok) throw new Error((await reply.json().catch(() => ({}))).error || path + " answered " + reply.status);
      await render();
    } catch (error) {
      button.disabled = false;
      window.alert(String(error.message || error));
    }
  });
  return button;
}

async function destinations() {
  const reply = await fetch("/api/destinations");
  if (reply.status === 404) return []; // this router family does not send NetFlow
  if (!reply.ok) throw new Error("/api/destinations answered " + reply.status);
  const data = await reply.json();
  const recorded = data.recordings.length > 0;
  const times = data.recordings.map((t) => stamp(t.started_ms) + " to " + stamp(t.ended_ms));
  return [
    el("h2", null, "Destinations"),
    el("p", { class: "sub" }, "Where each device sent data while recording was on, largest upload first. "
      + "Records are deleted after 30 days."),
    el("p", { class: "sub" }, recordingState(data)),
    el("p", { class: "actions" },
      actionButton(data.on ? "Stop recording" : "Start recording", "/api/recording", { on: !data.on }),
      !data.on && data.exporter_running && actionButton("Stop softflowd", "/api/recording", { on: false }),
      recorded && actionButton("Delete all recorded destinations", "/api/destinations/delete", {},
        "Delete all recorded destinations? This cannot be undone.")),
    recorded && el("details", { class: "sub" },
      el("summary", null, "Recorded " + times[0] + (times.length > 1 ? " and " + (times.length - 1) + " earlier" : "")),
      el("ul", null, times.map((t) => el("li", null, t)))),
    ...data.devices.map((device) => el("details", { class: "card" },
      el("summary", null, el("b", null, device.device), " " + routerBytes(device.up) + " up, "
        + routerBytes(device.down) + " down"),
      device.total > device.destinations.length
        && el("p", { class: "sub" }, "The " + device.destinations.length + " largest of " + device.total + "."),
      table([["Remote address"], ["Port"], ["Upload", "num"], ["Download", "num"]],
        device.destinations.map((d) => el("tr", null,
          el("td", { class: "wrap" }, d.remote_ip, lookup(d.remote_ip)), el("td", null, d.protocol + (d.port ? " " + d.port : "")),
          el("td", { class: "num" }, routerBytes(d.up)), el("td", { class: "num" }, routerBytes(d.down))))))),
    !data.devices.length && el("p", { class: "empty" }, recorded ? "No internet traffic recorded yet." : "Nothing recorded."),
  ].filter(Boolean);
}

async function dhcpLeases() {
  const data = await api("/api/dhcp-leases");
  return [
    el("h2", null, "DHCP leases"),
    el("p", { class: "sub" }, "Addresses assigned by the router. A lease can remain after a device disconnects."),
    data.last_good_ms ? el("p", { class: "sub" }, "Last successful read " + stamp(data.last_good_ms)) : null,
    data.leases.length ? card(null, table(
      [["Host name"], ["IP address"], ["MAC address"]],
      data.leases.map((lease) => el("tr", null,
        el("td", null, lease.hostname || "Unknown"),
        el("td", null, lease.ip), el("td", null, lease.mac || "Unavailable")))))
      : el("p", { class: "empty" }, data.last_good_ms === null
        ? "Waiting for the first successful lease read." : "No leases in the last read."),
  ].filter(Boolean);
}

function flowTable(flows, totalCount) {
  if (!flows.length) return el("p", { class: "empty" }, "Nothing was blocked apart from routine noise.");
  const cut = totalCount > flows.length
    && el("p", { class: "sub" }, "Showing the latest " + flows.length + " of " + totalCount + ".");
  return [cut, table(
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
      el("td", { class: "num" }, f.count))))];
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
        el("td", { class: "num" }, duration(a.seconds))))) : el("p", { class: "empty" }, emptyText(data.coverage.week, 168)),
      data.apps.length && partOf(data.coverage.week, 168)
        && el("p", { class: "sub" }, "Totals are " + partOf(data.coverage.week, 168) + ".")),
    card("Blocked, last 7 days",
      el("p", { class: "sub" }, data.blocked.routine + " routine blocks are folded away."),
      flowTable(data.blocked.other, data.blocked.other_total)),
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
    card("Blocked flows that are not routine", flowTable(b.other, b.other_total)),
  ];
}

// ---- sync state ----
const SOURCES = { devices: "Devices", dhcp_leases: "DHCP leases", device_traffic: "Traffic per device", connections: "Current connections", app_usage: "App usage",
                  flows: "Blocked traffic", flags: "Flags", destinations: "Destinations" };
// A Sync now request that did not complete stays on screen until a
// later one completes.
let syncRequestError = null;
const syncErrorLines = () => (syncRequestError ? [
  el("strong", null, "Sync now did not complete"),
  el("p", null, syncRequestError + ". Whether the sync ran could not be confirmed."),
] : []);

async function refreshStatus() {
  const s = await api("/api/status");
  const times = Object.values(s.last_good);
  byId("sync-state").textContent = times.length
    ? "Last good sync " + stamp(Math.min(...times)) : "Not synced yet";
  const failed = Object.entries((s.last_sync || {}).report || {}).filter(([, r]) => !r.ok);
  const alert = byId("alert");
  alert.hidden = !failed.length && !syncRequestError;
  alert.replaceChildren(...[
    ...syncErrorLines(),
    failed.length > 0 && el("strong", null, "The last sync failed for: "
      + failed.map(([name]) => SOURCES[name] || name).join(", ")),
    ...failed.map(([name, r]) => el("p", null, (SOURCES[name] || name) + ": " + r.error + ". "
      + (name === "destinations" ? "The next sync tries again." : s.last_good[name] ? "Showing data up to " + stamp(s.last_good[name]) + "."
                           : "No data from this source yet."))),
  ].filter(Boolean));
}

const leaseView = document.body.dataset.inventory === "dhcp-leases";

async function render() {
  hideTip();
  const [, view, argument] = location.hash.split("/");
  const views = leaseView ? { traffic: deviceTraffic, connections, destinations, leases: dhcpLeases }
    : { overview, report, devices, blocked, device: () => device(decodeURIComponent(argument || "")) };
  const name = Object.prototype.hasOwnProperty.call(views, view) ? view : Object.keys(views)[0];
  for (const link of document.querySelectorAll("nav a")) {
    link.classList.toggle("current", link.dataset.view === (name === "device" ? "devices" : name));
  }
  const main = byId("view");
  const token = ++renderCount;
  try {
    const parts = await views[name]();
    if (token !== renderCount) return; // a later view took over while this one loaded
    main.replaceChildren(...parts);
    if (parts.receipt !== undefined) markSeen(parts.receipt, token);
  } catch (error) {
    if (token !== renderCount) return;
    main.replaceChildren(el("h2", null, "The page could not load"), el("p", { class: "sub" }, String(error.message || error)));
  }
  // A status that fails to load leaves the view, and its report, on screen.
  await refreshStatus().catch(() => { byId("sync-state").textContent = "Sync state could not load"; });
}

byId("sync-now").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  button.textContent = "Syncing ...";
  try {
    await api("/api/sync", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    syncRequestError = null;
  } catch (error) {
    syncRequestError = String(error.message || error);
    // Shown now, so it survives a reload that fails too.
    byId("alert").hidden = false;
    byId("alert").replaceChildren(...syncErrorLines());
  }
  button.disabled = false;
  button.textContent = "Sync now";
  await render();
});
if (leaseView) {
  const tabs = { traffic: "Traffic per device", connections: "Current connections",
    destinations: "Destinations", leases: "DHCP leases" };
  document.querySelector("nav").replaceChildren(...Object.entries(tabs).map(([view, name]) =>
    el("a", { href: "#/" + view, "data-view": view }, name)));
}
window.addEventListener("hashchange", render);
render();
