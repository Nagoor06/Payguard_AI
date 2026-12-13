(() => {
  "use strict";
  // Timing metadata lives in this tab only. Never store URLs, bodies or cookie values.
  const points = [];
  const labels = [
    ["/health", "Health check"],
    ["/dashboard", "Dashboard"],
    ["/access/", "Session"],
    ["/collection-risk", "Invoice risk"],
    ["/notices", "Reminders"],
    ["/recurring", "Recurring bills"],
    ["/bank", "Bank matching"],
    ["/forecast", "Forecast"],
    ["/recovery", "Early collection"],
    ["/ask", "Assistant"],
    ["/receipts/", "Receipt review"],
    ["/records", "Ledger"],
    ["/payouts", "Payout review"],
    ["/storage", "Storage"],
  ];
  const ok = (p) => (p.code >= 200 && p.code < 300) || p.code === 304;
  const ms = (n) => (n == null ? "—" : (n < 1 ? "<1" : Math.round(n)) + " ms");
  const timing = (header, name) => {
    const match = (header || "").match(new RegExp("\\b" + name + ";dur=([\\d.]+)"));
    return match ? Number(match[1]) : null;
  };
  function measure(path, start, res) {
    const header = res?.headers.get("Server-Timing");
    const id = res?.headers.get("X-Request-ID") || "";
    const point = {
      label: labels.find(([part]) => path.split("?")[0].includes(part))?.[1] || "Other request",
      time: performance.now() - start,
      code: res?.status || 0,
      queue: timing(header, "queue"),
      app: timing(header, "app"),
      cache: res?.headers.get("X-View-Cache"),
      id: /^[a-f0-9]{16}$/.test(id) ? id : "",
    };
    points.push(point);
    if (points.length > 40) points.shift();
    repaint();
  }

  async function request(path, options = {}) {
    const read = (options.method || "GET") === "GET";
    for (let attempt = 0; ; attempt++) {
      const started = performance.now();
      let response;
      try {
        response = await fetch(path, options);
      } catch (err) {
        measure(path, started, null);
        throw err;
      }
      measure(path, started, response);
      const after = Number(response.headers.get("Retry-After"));
      // One retry with jitter, only for reads the server explicitly says can wait.
      if (!read || attempt || ![429, 503].includes(response.status) || !(after > 0 && after <= 3))
        return response;
      await response.body?.cancel();
      await new Promise((resolve) => setTimeout(resolve, after * 1000 + Math.random() * 240));
    }
  }

  function graph() {
    const highest = Math.max(10, ...points.map((p) => p.time));
    const width = 396 / Math.max(10, points.length);
    const columns = points.map((p, i) => {
      const height = Math.max(3, (p.time * 76) / highest);
      const x = 398 - (points.length - i) * width;
      const kind = !ok(p) ? "failed" : p.code === 304 || p.cache === "hit" ? "cached" : "fresh";
      return (
        '<rect class="' +
        kind +
        '" x="' +
        x +
        '" y="' +
        (81 - height) +
        '" width="' +
        (width - 3) +
        '" height="' +
        height +
        '" rx="2"><title>' +
        p.label +
        " · " +
        ms(p.time) +
        " · " +
        (p.code || "network error") +
        "</title></rect>"
      );
    });
    return (
      '<svg role="img" aria-label="Time to response headers in milliseconds, oldest to newest" viewBox="0 0 400 86"><path d="M0 5H400M0 43H400M0 81H400" stroke="#dde6f2" stroke-dasharray="4 3"/>' +
      columns.join("") +
      "</svg>"
    );
  }

  function repaint() {
    const view = document.querySelector("#sheet[open] #perfResults");
    if (!view) return;
    const times = points.map((p) => p.time).sort((a, b) => a - b);
    const percentile = (q) => ms(times[Math.ceil(times.length * q) - 1]);
    const cached = points.filter((p) => p.cache === "hit").length;
    const checked = points.filter((p) => p.cache === "hit" || p.cache === "miss").length;
    const saved = points.filter((p) => p.code === 304).length;
    const latest = points.slice(-5).reverse();
    const rows = latest
      .map((p) => {
        const status =
          p.code === 304
            ? "304 · unchanged"
            : !p.code
              ? "Offline"
              : p.code + (p.cache === "hit" ? " · cached" : "");
        return (
          '<details class="perfRow"><summary><span>' +
          p.label +
          '</span><span class="' +
          (ok(p) ? "" : "issue") +
          '">' +
          status +
          "</span><b>" +
          ms(p.time) +
          "</b></summary><div>Queue " +
          ms(p.queue) +
          " · App " +
          ms(p.app) +
          (p.id ? "<br>Request ID <code>" + p.id + "</code>" : "") +
          "</div></details>"
        );
      })
      .join("");
    const latestCheck = points.findLast((p) => p.label === "Health check");
    const state = latestCheck ? (ok(latestCheck) ? "API reachable" : "Check failed") : "No check yet";
    view.innerHTML =
      '<div class="perfStrip"><span class="' +
      (latestCheck && ok(latestCheck) ? "healthy" : "") +
      '">' +
      state +
      "</span><span>" +
      points.filter(ok).length +
      " of " +
      points.length +
      " successful</span></div>" +
      '<div class="perfItems"><div>Median<strong>' +
      percentile(0.5) +
      "</strong></div><div>95th percentile<strong>" +
      percentile(0.95) +
      "</strong></div><div>Cache hits<strong>" +
      (checked ? cached + " / " + checked : "—") +
      "</strong></div></div>" +
      '<div class="perfChart"><b>Time to response headers</b><small>Latest ' +
      points.length +
      " requests · newest on the right</small>" +
      graph() +
      "<div><span>Response</span><span>Reused</span><span>Failed</span></div></div>" +
      '<p class="perfNote">' +
      saved +
      " unchanged " +
      (saved === 1 ? "response" : "responses") +
      " saved a download. Cache hits count server lookups on the dashboard, forecast and risk views.</p>" +
      "<h3>Recent requests</h3>" +
      rows +
      '<p class="perfNote">Expand a request to see server queue and app time. The total also includes network time. This tab keeps the latest 40 measurements until you reload.</p>';
  }
  function open(showPanel, api) {
    showPanel(
      "Performance",
      '<div class="perfActions"><button type="button" id="perfPing" class="secondary">Check API</button><span role="status" id="perfMessage"></span></div><div id="perfResults"></div>',
    );
    repaint();
    const button = document.querySelector("#perfPing");
    const message = document.querySelector("#perfMessage");
    button.onclick = async () => {
      button.disabled = true;
      message.textContent = "Checking…";
      try {
        const status = await api("/api/health");
        message.textContent =
          "API " + status.version + " · " + (status.temporary ? "Temporary demo" : "Local workspace");
      } catch (err) {
        message.textContent = "Could not reach the API. Try again shortly.";
      } finally {
        button.disabled = false;
      }
    };
  }
  window.PLTraffic = { request, open };
})();
