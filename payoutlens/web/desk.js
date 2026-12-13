(() => {
  "use strict";
  const $ = (s) => document.querySelector(s),
    $$ = (s) => [...document.querySelectorAll(s)];
  const { api, money, esc: e, cents, notify } = window.PL,
    I = window.drawSymbol;
  const stage = $("#stage"),
    sheet = $("#sheet");
  let book = localStorage.getItem("pl-book") === "business" ? "business" : "demo";
  let days = Number(localStorage.getItem("pl-days")) || 30,
    data,
    route,
    state,
    request = 0,
    forecastToken = 0,
    charts = [],
    chartMode = "line",
    shown = 30,
    plan = {},
    forecastData,
    subscription = null;
  const views = {
    overview: ["layout-dashboard", "Overview"],
    transactions: ["arrow-right-left", "Transactions"],
    invoices: ["receipt-text", "Invoices"],
    expenses: ["wallet", "Expenses & bills"],
    planner: ["chart-no-axes-combined", "Cash planner"],
    bank: ["landmark", "Bank matching"],
    payouts: ["scan-search", "Payout review"],
  };
  const colors = [
    "#236cff",
    "#13ad87",
    "#ffb23d",
    "#8a72eb",
    "#ee7595",
    "#607b9c",
    "#1c99d6",
    "#bf6140",
  ];
  const chartBlue = "#236cff",
    chartGreen = "#0b9c73";

  if (![7, 30, 90, 180].includes(days)) days = 30;
  const root = () => `/api/books/${book}`;
  const sum = (a, k) => a.reduce((n, r) => n + r[k], 0);
  const date = (iso, long = false) =>
    new Date(iso.slice(0, 10) + "T12:00:00").toLocaleDateString("en-US", {
      day: "numeric",
      month: "short",
      ...(long ? { year: "numeric" } : {}),
    });
  const offset = (s, n) => {
    const d = new Date(s + "T12:00:00Z");
    d.setUTCDate(d.getUTCDate() + n);
    return d.toISOString().slice(0, 10);
  };
  const abbr = (value) =>
    new Intl.NumberFormat("en-US", {
      maximumFractionDigits: 1,
      notation: "compact",
      style: "currency",
      currency: "USD",
    }).format(value / 100);

  const record = (id) => data.records.find((r) => r.id === id);
  const invoices = () => data.records.filter((r) => r.kind === "invoice");
  const bills = () => data.records.filter((r) => r.kind === "expense");
  const periodFlows = () => data.movements.filter((m) => m.date >= data.summary.series[0].date);
  const initials = (name) =>
    name
      .split(/\s+/)
      .slice(0, 2)
      .map((t) => t[0])
      .join("")
      .toUpperCase();
  const anchor = (path, text, cls = "blueLink") => `<a class="${cls}" href="#${e(path)}">${text}</a>`;
  const action = (name, label, cls = "blueLink", id = "", attrs = "") =>
    `<button type="button" class="${cls}" data-cmd="${name}" data-id="${e(id)}" ${attrs}>${label}</button>`;
  const empty = (title, detail = "") =>
    `<div class="blank">${I("inbox")}<b>${e(title)}</b>${e(detail)}</div>`;
  const field = (label, name, value = "", attrs = "", type = "text") =>
    `<label>${label}<input type="${type}" name="${name}" value="${e(value)}" ${attrs}></label>`;
  const option = (v, label, chosen) =>
    `<option value="${e(v)}" ${chosen === v ? "selected" : ""}>${e(label)}</option>`;
  const range = () =>
    `<label class="range">${I("calendar-days")}<select aria-label="Date range" id="duration">${[7, 30, 90, 180].map((n) => option(n, `Last ${n} days`, days)).join("")}</select></label>`;
  const title = (label, sub, tools = "") =>
    `<div class="pageTitle"><div><h1>${label}</h1><p>${sub}</p></div><div class="flex wrap">${tools}</div></div>`;
  const exportBtn = (kind) =>
    `<a class="secondary" href="${root()}/export.csv?view=${kind}&days=${days}" download>${I("download")}Export</a>`;
  const billIssues = () => bills().filter((r) => r.balance && r.due <= offset(data.today, 7));
  const anomalies = () => bills().filter((r) => r.unusual && r.issued >= data.summary.series[0].date);
  const pending = () =>
    PL.getItems().filter(
      (p) =>
        (p.origin === "sample") === (book === "demo") && p.finding !== "clear" && p.state !== "reviewed",
    );
  const nameCash = (n) => `${n > 0 ? "+" : ""}${money(n)}`;
  function showPanel(label, html, cls = "") {
    sheet.className = cls;
    sheet.innerHTML = `<div class="modalHead"><h2 id="panelHeading">${e(label)}</h2>${action("close", I("x"), "ic", "", 'aria-label="Close dialog"')}</div><div class="modalBody">${html}<p class="error" hidden role="alert"></p></div>`;
    sheet.setAttribute("aria-labelledby", "panelHeading");
    if (!sheet.open) sheet.showModal();
    sheet.scrollTop = 0;
  }
  function fail(error) {
    if (sheet.open) {
      const el = $("#sheet .error");
      el.textContent = error.message;
      el.hidden = false;
      el.scrollIntoView({ block: "nearest" });
    } else notify(error.message);
  }
  function navigate(path) {
    sheet.close();
    document.body.classList.remove("menuOpen");
    if (location.hash === "#" + path) start().catch(fail);
    else location.hash = path;
  }
  function side() {
    const n = data.summary.over_count,
      q = pending().length;
    $("#workspace").innerHTML =
      `<span class="monogram">${e(initials(data.profile.name))}</span><span><strong>${e(data.profile.name)}</strong><small>${book === "demo" ? "Demo business" : "My workspace"}</small></span>${I("chevron-down")}`;
    $("#destinations").innerHTML = Object.entries(views)
      .map(([k, [symbol, label]]) => {
        const amount = k === "invoices" ? n : k === "payouts" ? q : k === "bank" ? data.bank_open : 0;
        return (
          (k === "overview"
            ? '<div class="railLabel">Workspace</div>'
            : k === "planner"
              ? '<div class="railLabel">Plan & review</div>'
              : "") +
          `<a href="#${k}" ${route === k ? 'aria-current="page"' : ""}>${I(symbol)}${label}${amount ? `<small>${amount}</small>` : ""}</a>`
        );
      })
      .join("");
    $("#bell i").hidden = !alerts().length;
    document.title = `${views[route][1]} · PayoutLens`;
  }
  async function refresh() {
    const token = ++request;
    const d = await api(`${root()}/dashboard?days=${days}`);
    if (token !== request) return false;
    data = d;
    side();
    flows.reminders().catch(() => {});
    return true;
  }
  function clearGraphs() {
    charts.forEach((c) => c.destroy());
    charts = [];
    forecastToken++;
    clearTimeout(subscription);
  }
  async function start() {
    const [path, params] = location.hash.slice(1).split("?");
    const [k, pid] = path.split("/");
    route = Object.hasOwn(views, k) ? k : "overview";
    state = new URLSearchParams(params);
    shown = 30;
    document.body.classList.remove("menuOpen");
    sheet.close();
    clearGraphs();
    await PL.ready;
    if (account.temporary) book = "demo";
    if (!(await refresh())) return;
    stage.hidden = route === "payouts";
    $("#payoutView").hidden = route !== "payouts";
    if (route === "payouts") await PL.show(pid);
    else draw();
    window.scrollTo(0, 0);
  }
  function draw() {
    clearGraphs();
    if (route === "overview") overview();
    else if (route === "invoices" || route === "expenses") documentsPage();
    else if (route === "transactions") transactions();
    else if (route === "bank") flows.bankPage().catch(fail);
    else if (route === "planner") planner();
  }
  async function changed(message) {
    sheet.close();
    if (await refresh()) {
      draw();
      notify(message);
    }
  }
  function alerts() {
    let result = [],
      s = data.summary,
      soon = billIssues(),
      odd = anomalies(),
      q = pending();
    if (data.bank_open)
      result.push([
        "landmark",
        "sky",
        data.bank_open + " bank " + (data.bank_open === 1 ? "line" : "lines") + " to review",
        "Compare with recorded payments",
        "bank",
      ]);
    if (s.over_count)
      result.push([
        "calendar-clock",
        "rose",
        `${s.over_count} overdue invoice${s.over_count === 1 ? "" : "s"}`,
        `${money(s.overdue)} awaiting collection`,
        "invoices?filter=overdue",
      ]);
    if (soon.length)
      result.push([
        "calendar-days",
        "gold",
        `${money(sum(soon, "balance"))} in bills`,
        `Overdue or due in the next 7 days`,
        "expenses?filter=soon",
      ]);
    if (q.length)
      result.push([
        "scan-search",
        "sky",
        `${q.length} payout${q.length === 1 ? "" : "s"} to check`,
        "Review duplicates and missing evidence",
        "payouts/" + q[0].payout_id,
      ]);
    if (odd.length)
      result.push([
        "activity",
        "violet",
        `${odd.length} unusual expense${odd.length === 1 ? "" : "s"}`,
        `Above the category’s usual range`,
        "expenses?filter=unusual",
      ]);
    return result;
  }
  function todo() {
    return (
      alerts()
        .map(([icon, cls, t, sub, path]) =>
          anchor(
            path,
            `<span class="disc ${cls}">${I(icon)}</span><span><b>${t}</b><small>${sub}</small></span>${I("chevron-right")}`,
            "task",
          ),
        )
        .join("") || empty("All caught up", "No current exceptions.")
    );
  }
  function metric(label, amount, foot, icon, cls, path, arr) {
    const min = Math.min(...arr),
      max = Math.max(...arr);
    const pts = arr
      .map(
        (n, i) =>
          `${((i * 88) / Math.max(arr.length - 1, 1)).toFixed(1)},${(28 - (23 * (n - min)) / (max - min || 1)).toFixed(1)}`,
      )
      .join(" ");
    const line =
      arr.length > 1
        ? `<svg class="spark ${cls}" viewBox="0 0 90 34" aria-hidden="true"><polygon points="0,34 ${pts} 88,34"/><polyline points="${pts}"/></svg>`
        : "";
    return anchor(
      path,
      `<div class="metricCap"><span class="disc ${cls}">${I(icon)}</span>${e(label)}</div><div class="kAmount">${money(amount)}</div><div class="trend">${foot}${line}</div>`,
      "stat",
    );
  }
  function change(field) {
    let prev = data.summary.previous[field],
      diff = data.summary.totals[field] - prev;
    if (!prev) return `<small>${!diff ? "No activity" : "New activity"}</small>`;
    const good = field === "spend" ? diff <= 0 : diff >= 0;
    return `<span class="${good ? "greenText" : "redText"}">${I(diff >= 0 ? "trending-up" : "trending-down")}${Math.abs((diff / prev) * 100).toFixed(1)}%</span><small>vs prior</small>`;
  }
  function bins() {
    const series = data.summary.series,
      size = { 7: 1, 30: 2, 90: 6, 180: 12 }[days],
      a = [];
    for (let i = 0; i < series.length; i += size) {
      const span = series.slice(i, i + size);
      a.push({
        from: span[0].date,
        to: span.at(-1).date,
        cash: span.at(-1).cash,
        income: sum(span, "income"),
        spend: sum(span, "spend"),
      });
    }
    return a;
  }
  function overview() {
    const s = data.summary,
      t = s.totals,
      d = bins(),
      movements = periodFlows();
    const stats = [
      metric(
        "Cash on hand",
        data.cash,
        `<small>As of ${date(data.today)}</small>`,
        "landmark",
        "sky",
        "transactions",
        d.map((n) => n.cash),
      ),
      metric(
        "Money in",
        t.income,
        change("income"),
        "arrow-down-left",
        "mint",
        "transactions?filter=in",
        d.map((n) => n.income),
      ),
      metric(
        "Money out",
        t.spend,
        change("spend"),
        "arrow-up-right",
        "violet",
        "transactions?filter=out",
        d.map((n) => n.spend),
      ),
      metric(
        "Open invoices",
        s.open_invoices,
        `<small class="${s.over_count ? "redText" : ""}">${s.over_count ? `${money(s.overdue)} overdue` : "None overdue"}</small>`,
        "receipt-text",
        "gold",
        "invoices?filter=open",
        [],
      ),
    ].join("");
    stage.innerHTML =
      title(
        "Business overview",
        `Cash activity from ${date(s.series[0].date)} to ${date(data.today, true)} · USD`,
        range() + exportBtn("transactions"),
      ) +
      `<div class="stats">${stats}</div>
 <div class="split primaryCharts">
  <section class="box">
   <div class="rowBetween"><h2>Cash flow</h2><div class="segments">${["line", "bar"].map((mode) => action("chart", I(mode === "line" ? "chart-spline" : "chart-column"), chartMode === mode ? "selected" : "", mode, `aria-label="${mode} chart" aria-pressed="${chartMode === mode}"`)).join("")}</div></div>
   <div class="rowBetween summaryStrip"><div><strong>${nameCash(t.income - t.spend)}</strong><span>net cash flow</span></div><div id="legends"></div></div>
   <div class="plot"><canvas id="flow" role="img" aria-label="Money in and out. Select a period to see payments."></canvas></div>
  </section>
  <section class="box spender"><div class="rowBetween"><h2>Spending by category</h2>${anchor("transactions?filter=out", I("arrow-up-right") + '<span class="visuallyHidden">View all spending</span>', "ic")}</div>
   <div id="breakdown"></div>
  </section></div>
  <div class="split">
   <section class="box"><div class="rowBetween"><h2>Recent transactions</h2>${anchor("transactions", "View all " + I("arrow-right"))}</div>
   <div class="movements">${movements.slice(0, 5).map(moveRow).join("") || empty("No payments yet", "Record a received payment or a paid expense.")}</div></section>
   <section class="box"><div class="rowBetween"><h2>Needs attention</h2><span class="countLabel">${alerts().length}</span></div>${todo()}</section>
  </div>`;
    const graph = cartesian(
      "flow",
      d.map((x) => date(x.from)),
      [
        ["Money in", d.map((x) => x.income), chartGreen],
        ["Money out", d.map((x) => x.spend), chartBlue],
      ],
      chartMode,
      (i) => movementsPanel(d[i].from, d[i].to),
      (i) => `${date(d[i].from)}${d[i].from === d[i].to ? "" : " – " + date(d[i].to)}`,
    );
    $("#legends").innerHTML = ["Money in", "Money out"]
      .map((t, i) =>
        action(
          "legend",
          `<i class="dotColor c${i ? 0 : 1}"></i>${t}`,
          "legend",
          i,
          `aria-pressed="true"`,
        ),
      )
      .join("");
    $("#legends").onclick = (ev) => {
      const btn = ev.target.closest(".legend");
      if (!btn) return;
      const i = +btn.dataset.id;
      const enabled = !graph.isDatasetVisible(i);
      graph.setDatasetVisibility(i, enabled);
      btn.setAttribute("aria-pressed", enabled);
      graph.update();
    };
    breakdown();
  }
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
  Chart.defaults.font.family = "Inter, system-ui, sans-serif";
  Chart.defaults.font.size = 11;
  Chart.defaults.color = "#687690";
  Chart.defaults.animation.duration = reduced ? 0 : 300;
  const tips = {
    padding: 12,
    backgroundColor: "#102746",
    cornerRadius: 9,
    displayColors: true,
    boxPadding: 4,
    titleFont: { size: 12 },
    bodyFont: { size: 12 },
    bodySpacing: 7,
  };
  function cartesian(el, labels, lines, type, hit, describe) {
    let bar = type === "bar";
    let graph = new Chart($("#" + el), {
      type,
      data: {
        labels,
        datasets: lines.map(([label, values, color, dash], i) => ({
          label,
          data: values,
          borderColor: color,
          backgroundColor: bar
            ? color
            : (ctx) => {
                const { ctx: g, chartArea: a } = ctx.chart;
                if (!a) return color;
                const fill = g.createLinearGradient(0, a.top, 0, a.bottom);
                fill.addColorStop(0, color + "30");
                fill.addColorStop(1, color + "01");
                return fill;
              },
          borderWidth: bar ? 0 : 2.5,
          fill: !bar && !dash,
          borderRadius: 5,
          borderDash: dash || [],
          pointRadius: 0,
          pointHoverRadius: 4.5,
          pointHoverBackgroundColor: color,
          pointHoverBorderColor: "#fff",
          pointHoverBorderWidth: 2,
          cubicInterpolationMode: "monotone",
          tension: 0.32,
          maxBarThickness: 24,
        })),
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        onHover: (ev, points) => {
          ev.native.target.style.cursor = points.length ? "pointer" : "default";
        },
        onClick: (ev, points) => {
          if (points.length) hit(points[0].index);
        },
        plugins: {
          legend: { display: false },
          tooltip: {
            ...tips,
            callbacks: {
              title: (items) => describe(items[0].dataIndex),
              label: (ctx) => `${ctx.dataset.label}    ${money(ctx.raw)}`,
            },
          },
        },
        scales: {
          x: {
            grid: { display: false },
            border: { display: false },
            ticks: { maxRotation: 0, minRotation: 0, maxTicksLimit: 8, autoSkipPadding: 14, padding: 9 },
          },
          y: {
            beginAtZero: el === "flow",
            border: { display: false },
            grid: { color: "#e9eef4" },
            ticks: { maxTicksLimit: 6, callback: (v) => abbr(v), padding: 9 },
          },
        },
      },
    });
    charts.push(graph);
    return graph;
  }
  function breakdown() {
    const cats = Object.entries(data.summary.categories);
    if (!cats.length) {
      $("#breakdown").innerHTML = empty(
        "No expenses in this period",
        "Record an expense or change the range.",
      );
      return;
    }
    $("#breakdown").innerHTML =
      `<div class="ring"><canvas id="donut" role="img" aria-label="Expense distribution by category"></canvas><div><small>Total out</small><b>${money(data.summary.totals.spend)}</b></div></div>
 <div class="keys">${cats.map(([k, n], i) => anchor("transactions?category=" + encodeURIComponent(k), `<i class="dotColor c${i}"></i>${e(k)}<b>${Math.round((n * 100) / data.summary.totals.spend)}%</b>`, "key")).join("")}</div>`;
    const chart = new Chart($("#donut"), {
      type: "doughnut",
      data: {
        labels: cats.map((x) => x[0]),
        datasets: [
          {
            data: cats.map((x) => x[1]),
            backgroundColor: colors,
            borderWidth: 2,
            borderRadius: 3,
            hoverOffset: 7,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        cutout: "73%",
        layout: { padding: 6 },
        onHover: (ev, p) => {
          ev.native.target.style.cursor = p.length ? "pointer" : "default";
          $(".ring>div").hidden = !!p.length;
        },
        onClick: (ev, p) => {
          if (p.length) navigate("transactions?category=" + encodeURIComponent(cats[p[0].index][0]));
        },
        plugins: {
          legend: { display: false },
          tooltip: { ...tips, callbacks: { label: (ctx) => money(ctx.raw) } },
        },
      },
    });
    charts.push(chart);
    $("#donut").onmouseleave = () => ($(".ring>div").hidden = false);
    $$(".key").forEach((item, i) => {
      item.onmouseenter = () => {
        chart.setActiveElements([{ datasetIndex: 0, index: i }]);
        chart.update("none");
        $(".ring small").textContent = cats[i][0];
        $(".ring b").textContent = money(cats[i][1]);
      };
      item.onmouseleave = () => {
        chart.setActiveElements([]);
        chart.update("none");
        $(".ring small").textContent = "Total out";
        $(".ring b").textContent = money(data.summary.totals.spend);
      };
    });
  }
  function moveRow(m) {
    const incoming = m.value >= 0;
    return action(
      "detail",
      `<span class="disc ${incoming ? "mint" : "sky"}">${I(incoming ? "arrow-down-left" : "arrow-up-right")}</span><span class="party"><b>${e(m.party)}</b><small>${e(m.category)}</small></span><span class="stamp">${date(m.date)}</span><b class="${incoming ? "greenText" : ""}">${nameCash(m.value)}</b>${I("chevron-right")}`,
      "move",
      m.id,
    );
  }
  function movementsPanel(from, to) {
    const rows = data.movements.filter((m) => m.date >= from && m.date <= to);
    showPanel(
      date(from) + (from === to ? "" : " – " + date(to)),
      `<p class="muted">${rows.length} movements · ${nameCash(sum(rows, "value"))} net</p>${rows.map(moveRow).join("") || empty("No cash movements")}`,
    );
  }
  const bar = (options, selected) =>
    `<div class="chips">${Object.entries(options)
      .map(([k, label]) =>
        action("filter", label, k === selected ? "on" : "", k, `aria-pressed="${k === selected}"`),
      )
      .join("")}</div>`;
  const listSearch = () =>
    `<label class="localSearch">${I("search")}<input id="lookup" maxlength="256" aria-label="Filter results" placeholder="Search name or ID"></label>`;
  function transactions() {
    stage.innerHTML =
      title(
        "Transactions",
        "Cash received and spent, including linked processing fees.",
        anchor("bank", I("landmark") + "Bank matching", "secondary") +
          range() +
          exportBtn("transactions"),
      ) +
      `<section class="box"><div class="rowBetween wrap">${bar({ all: "All", in: "Money in", out: "Money out" }, state.get("filter") || "all")}${listSearch()}</div>
 <div id="categoryBar"></div><div id="listRows"></div></section>`;
    const category = state.get("category");
    if (category)
      $("#categoryBar").innerHTML = action("filter", `${e(category)} ${I("x")}`, "secondary", "all");
    renderRows();
  }
  function documentsPage() {
    const inv = route === "invoices";
    const list = inv ? invoices() : bills(),
      open = list.filter((x) => x.balance),
      late = open.filter((x) => x.late),
      soon = open.filter((x) => !x.late && x.due <= offset(data.today, 7));
    const choices = {
      all: "All",
      open: "Outstanding",
      overdue: "Overdue",
      paid: "Paid",
      ...(!inv ? { unusual: "Unusual" } : {}),
    };
    const categories = [
      ["Outstanding", open, "open"],
      ["Overdue", late, "overdue"],
      ["Due within 7 days", soon, "next"],
    ];
    const filter = state.get("filter") || "all";
    stage.innerHTML =
      title(
        inv ? "Invoices" : "Expenses & bills",
        inv
          ? "Track customer balances and prepare follow-ups."
          : "Monitor bills, vendor payments and unusual spending.",
        (inv
          ? action("risk", I("chart-no-axes-combined") + "Late payment risk", "secondary")
          : action("rules", I("calendar-clock") + "Recurring bills", "secondary") +
            action("scan", I("scan-line") + "Scan receipt", "secondary")) +
          exportBtn(inv ? "invoice" : "expense") +
          action(
            inv ? "invoice" : "expense",
            I("plus") + (inv ? "New invoice" : "Add expense"),
            "primary",
          ),
      ) +
      `<div class="triple">${categories.map(([label, rows, key], i) => action("filter", `<span>${label}</span><strong>${money(sum(rows, "balance"))}</strong><small>${rows.length} ${inv ? "invoice" : "bill"}${rows.length === 1 ? "" : "s"}</small>`, "stat " + (key === filter ? "on" : "") + (i === 1 ? " late" : ""), key)).join("")}</div>
 <section class="box"><div class="rowBetween wrap">${bar(choices, filter)}${listSearch()}</div>
 ${filter === "soon" || filter === "next" ? '<p class="filterText">Showing ' + (filter === "soon" ? "overdue and upcoming items" : "upcoming items") + " through " + date(offset(data.today, 7)) + ".</p>" : filter === "unusual" ? '<p class="filterText">Paid expenses above the usual size for their category, across all dates. Open a record to see why.</p>' : ""}
 <div id="listRows"></div></section>`;
    renderRows();
  }
  function renderRows() {
    let f = state.get("filter") || "all",
      q = $("#lookup").value.trim().toLowerCase(),
      cat = state.get("category");
    const exportLink = $("#stage a[download]");
    if (exportLink) {
      const url = new URL(exportLink.href);
      url.searchParams.set("mode", f);
      url.searchParams.set("category", cat || "");
      url.searchParams.set("q", q);
      exportLink.href = url.href;
    }
    if (route === "transactions") {
      const rows = periodFlows().filter(
        (m) =>
          (!cat || cat === m.category) &&
          (!(f === "in" || f === "out") || (f === "in" ? m.value > 0 : m.value < 0)) &&
          `${m.party} ${m.id} ${m.category}`.toLowerCase().includes(q),
      );
      $("#listRows").innerHTML =
        `<div class="rowBetween totalLine"><b>${rows.length} movements</b><b>${nameCash(sum(rows, "value"))} net</b></div>` +
        rows.slice(0, shown).map(moveRow).join("") +
        more(rows.length);
      return;
    }
    const rows = (route === "invoices" ? invoices() : bills()).filter(
      (x) =>
        `${x.party} ${x.id} ${x.category || ""} ${x.detail}`.toLowerCase().includes(q) &&
        (f === "all" ||
          (f === "open" && x.balance) ||
          (f === "overdue" && x.late) ||
          (f === "paid" && !x.balance) ||
          (f === "unusual" && x.unusual) ||
          (f === "soon" && x.balance && x.due <= offset(data.today, 7)) ||
          (f === "next" && x.balance && !x.late && x.due <= offset(data.today, 7))),
    );
    const sort = state.get("sort") || "due",
      desc = state.get("desc") === "1";
    rows.sort(
      (a, b) =>
        Number(!a.balance) - Number(!b.balance) ||
        (sort === "party"
          ? a.party.localeCompare(b.party)
          : sort === "due"
            ? (a.balance ? 1 : -1) * a.due.localeCompare(b.due)
            : a[sort] - b[sort]) * (desc ? -1 : 1),
    );
    const hdr = (k, n) =>
      action(
        "sort",
        e(n) + I(k === sort ? (desc ? "arrow-down" : "arrow-up") : "arrow-up-down"),
        "sortCol",
        k,
      );
    $("#listRows").innerHTML =
      `<div class="recordHead recordLine">${hdr("party", route === "invoices" ? "Customer" : "Vendor")}${hdr("due", "Due date")}${hdr("amount", "Total")}${hdr("balance", "Balance")}<span>Status</span></div>` +
      rows
        .slice(0, shown)
        .map((r) =>
          action(
            "detail",
            `<span class="party"><b>${e(r.party)}</b><small>${e(r.id)} ${r.category ? `· ${e(r.category)}` : ""}</small></span><span>${date(r.due, true)}</span><span class="itemTotal">${money(r.amount)}</span><b>${money(r.balance)}</b><span>${statusBadge(r)}</span>${I("chevron-right")}`,
            "recordLine rowHit",
            r.id,
          ),
        )
        .join("") +
      more(rows.length);
  }
  function statusBadge(r) {
    const status = r.unusual ? "unusual" : r.status;
    return `<span class="pill ${status}">${{ paid: "Paid", overdue: "Overdue", partial: "Partial", open: "Open", unusual: "Paid · unusual" }[status]}</span>`;
  }
  function more(length) {
    return !length
      ? empty("No matching entries", "Try a different filter or add a new record.")
      : length > shown
        ? action("more", `Show more (${length - shown} left)`, "moreBtn")
        : "";
  }
  const defaults = () => ({ days: 30, delay: 7, collection: 100, extra: 0, extra_day: 7 });
  function planner() {
    if (!plan.days) plan = defaults();
    if (state.has("delay")) {
      const args = defaults();
      for (const key of Object.keys(args)) {
        if (state.has(key)) {
          const val = Number(state.get(key));
          if (Number.isSafeInteger(val) && val >= 0) args[key] = val;
          state.delete(key);
        }
      }
      if (![14, 30, 60, 90].includes(args.days)) args.days = 30;
      args.delay = Math.min(60, args.delay);
      args.collection = Math.min(100, args.collection);
      args.extra_day = Math.max(1, Math.min(args.days, args.extra_day));
      plan = args;
    }
    stage.innerHTML =
      title(
        "Cash planner",
        "Compare your reserve with projected cash after invoices, bills and recurring commitments.",
        `<select id="period" aria-label="Projection period">${[14, 30, 60, 90].map((n) => option(n, "Next " + n + " days", plan.days)).join("")}</select>` +
          action("savePlan", I("plus") + "Save scenario", "primary"),
      ) +
      `<div class="plannerGrid"><section class="box"><div class="rowBetween"><h2>Projected cash</h2>${action("method", I("info") + "How it works")}</div>
 <div id="projection" aria-live="polite"></div>
 <div class="plot future"><canvas id="future" role="img" aria-label="Projected cash. Select a date for a breakdown."></canvas></div>
 <div class="legendStrip"><span><i class="dotColor c5"></i>Base case</span><span><i class="dotColor c0"></i>Your scenario</span><span><i class="dotColor floor"></i>Reserve</span></div>
 <div id="warning"></div></section>
 <section class="box controls"><div class="rowBetween"><h2>Assumptions</h2>${action("reset", I("undo-2") + "Reset")}</div>
 <label>Collection delay <output id="lag"></output><input type="range" id="delay" min="0" max="60" value="${plan.delay}"></label>
 <label>Amount collected <output id="percentage"></output><input type="range" id="collect" min="0" max="100" value="${plan.collection}"></label>
 <div class="formGrid">${field("Extra cost ($)", "extra", plan.extra / 100, 'id="extra" min="0" max="1000000000" step="0.01" required', "number")}
 ${field("On day", "extraDay", plan.extra_day, `id="extraDay" min="1" max="${plan.days}" required`, "number")}</div>
 <label>Cash reserve <output>${money(data.profile.reserve)}</output>${action("settings", "Change reserve")}</label>
 <label>Saved scenarios<select id="loadPlan"><option value="">${data.plans.length ? "Select a scenario" : "No saved scenarios"}</option>${data.plans.map((p, i) => option(i, p.name, -1)).join("")}</select></label>
 </section></div><section class="box schedule"><div class="rowBetween"><h2>Daily breakdown</h2>${action("daily", "Include quiet days")}</div><div id="calendar"></div></section>`;
    $("#period").onchange = (ev) => {
      plan.days = Number(ev.target.value);
      plan.extra_day = Math.min(plan.days, plan.extra_day);
      draw();
    };
    $("#loadPlan").onchange = (ev) => {
      if (ev.target.value !== "") {
        plan = { ...data.plans[Number(ev.target.value)].scenario };
        draw();
      }
    };
    $$(".controls input").forEach(
      (input) =>
        (input.oninput = () => {
          clearTimeout(subscription);
          forecastToken++;
          if (!readPlan()) return;
          subscription = setTimeout(recalculate, 100);
        }),
    );
    readPlan();
    recalculate();
  }
  function readPlan() {
    $("#lag").textContent = $("#delay").value + " days";
    $("#percentage").textContent = $("#collect").value + "%";
    if (!$("#extra").checkValidity() || !$("#extraDay").checkValidity()) {
      $("#warning").innerHTML =
        '<p class="redText">Showing the last valid projection. Check the cost and day.</p>';
      return false;
    }
    plan = {
      ...plan,
      delay: +$("#delay").value,
      collection: +$("#collect").value,
      extra: Math.round(+$("#extra").value * 100),
      extra_day: +$("#extraDay").value,
    };
    return true;
  }
  let allDays = false;
  async function recalculate() {
    const token = ++forecastToken;
    try {
      const result = await api(root() + "/forecast", "POST", plan);
      if (token !== forecastToken) return;
      forecastData = result;
      const { base: b, case: s } = result,
        low = s.lowest,
        gap = low.cash - s.reserve;
      const key = (i) => s.series.findIndex((r) => r.date === i);
      $("#projection").innerHTML =
        `<div class="projectionRow"><div><small>Ending cash</small><strong>${money(s.ending)}</strong></div>
 ${action("day", `<small>Lowest · ${date(low.date)}</small><strong class="${gap < 0 ? "redText" : "greenText"}">${money(low.cash)}</strong>`, "amountLink", key(low.date))}
 <div><small>Base case low</small><strong>${money(b.lowest.cash)}</strong></div></div>`;
      const lines = [
        ["Base case", b.series.map((x) => x.cash), "#607b9c", [5, 5]],
        ["Your scenario", s.series.map((x) => x.cash), chartBlue],
        ["Reserve", s.series.map(() => s.reserve), "#db7535", [3, 4]],
      ];
      if (charts.length) {
        const graph = charts[0];
        lines.forEach((l, i) => (graph.data.datasets[i].data = l[1]));
        graph.update("none");
      } else
        cartesian(
          "future",
          s.series.map((r) => date(r.date)),
          lines,
          "line",
          (i) => dayPanel(i),
          (i) => date(s.series[i].date, true),
        );
      $("#warning").innerHTML = action(
        "day",
        `${I(gap < 0 ? "triangle-alert" : "circle-check")}<span><b>${money(Math.abs(gap))} ${gap < 0 ? "below" : "above"} reserve at the low point</b><small>${s.breach ? "First shortfall on " + date(s.breach) : "Within reserve throughout"} · View ${date(low.date)} movements</small></span>${I("chevron-right")}`,
        "task result " + (s.breach ? "risk" : "safe"),
        key(low.date),
      );
      if (s.breach)
        $("#warning").insertAdjacentHTML(
          "beforeend",
          action(
            "recover",
            I("hand-coins") + "Compare early payment options" + I("arrow-right"),
            "recoveryBtn",
          ),
        );
      schedule();
    } catch (err) {
      if (token === forecastToken)
        $("#warning").innerHTML =
          `<p class="redText">${e(err.message)} · Reload to refresh projections.</p>`;
    }
  }
  function schedule() {
    const { base: b, case: s } = forecastData;
    $('button[data-cmd="daily"]').textContent = allDays
      ? "Only days with activity"
      : "Include quiet days";
    const rows = s.series
      .map((r, i) => {
        const base = b.series[i],
          names = r.events.map((a) => e(a.party));
        if (!allDays && !names.length && !base.events.length) return "";
        return action(
          "day",
          `<span>${date(r.date)}</span><span>${names.join(", ") || "No scenario activity"}</span><span>${money(base.cash)}</span><b class="${r.cash < s.reserve ? "redText" : ""}">${money(r.cash)}</b>${I("chevron-right")}`,
          "scheduleRow rowHit",
          i,
        );
      })
      .join("");
    $("#calendar").innerHTML = rows
      ? `<div class="scheduleRow recordHead"><span>Date</span><span>Scenario entries</span><span>Base close</span><span>Scenario close</span></div>${rows}`
      : empty("No scheduled activity", "Try a longer period or add an open bill or invoice.");
  }
  function changedReceipts(b, s, i) {
    const received = new Map();
    const flow = (series) =>
      series
        .slice(0, i + 1)
        .flatMap((r) => r.events)
        .filter((a) => a.amount > 0);
    for (const a of flow(s.series)) received.set(a.id, a.amount);
    const affected = flow(b.series).filter((a) => (received.get(a.id) || 0) < a.amount);
    if (!affected.length) return "";
    return (
      "<h3>Receipts reduced or delayed by this date</h3>" +
      affected
        .map((a) => {
          const missing = a.amount - (received.get(a.id) || 0),
            future = s.series.slice(i + 1).find((r) => r.events.some((v) => v.id === a.id));
          const reason = future
            ? "Expected " + date(future.date)
            : received.has(a.id)
              ? "Partially collected"
              : s.scenario.collection
                ? "Outside the forecast"
                : "No collection";
          return choice(
            "detail",
            "receipt-text",
            a.party + " · " + money(missing) + " less",
            a.id + " · " + reason,
            a.id,
          );
        })
        .join("")
    );
  }

  function dayPanel(i) {
    const { base: b, case: s } = forecastData;
    const section = (p, label) => {
      const row = p.series[i];
      return (
        `<h3>${label}</h3><div class="linePair">Starting cash <b>${money(i ? p.series[i - 1].cash : row.cash)}</b></div>` +
        row.events
          .map((a) => {
            const text = `<span>${e(a.party)} <small>${e(a.id || (a.rule ? "Recurring · awaiting review" : "Scenario only"))}</small></span><b>${nameCash(a.amount)}</b>`;
            if (a.rule) return action("rules", text + I("chevron-right"), "rowHit linePair");
            return a.id
              ? action("detail", text + I("chevron-right"), "rowHit linePair", a.id)
              : `<div class="linePair">${text}</div>`;
          })
          .join("") +
        `<div class="linePair emphasis">Closing cash <strong class="${row.cash < s.reserve ? "redText" : ""}">${money(row.cash)}</strong></div>`
      );
    };
    showPanel(
      date(s.series[i].date, true),
      section(s, "Your scenario") +
        changedReceipts(b, s, i) +
        section(b, "Base case") +
        `<p class="muted">Reserve ${money(s.reserve)} · ${nameCash(s.series[i].cash - b.series[i].cash)} vs base case</p>` +
        `<div class="rowBetween">${i ? action("day", I("chevron-left") + "Previous day", "blueLink", i - 1) : "<span></span>"}${i < s.series.length - 1 ? action("day", "Next day" + I("chevron-right"), "blueLink", i + 1) : ""}</div>`,
    );
  }
  function method() {
    showPanel(
      "How the forecast works",
      `<p>Start with ${money(data.cash)} on hand. Add unpaid invoice balances and subtract open bills on their expected payment days. Each point is the closing balance for one day.</p>
 <h3>When is an invoice likely to arrive?</h3><p>For customers with at least three settled invoices, we add their median delay from up to 12 recent payments. Otherwise we use the due date. Overdue invoices start seven days from today. Bills use their due date. Active recurring commitments appear until skipped or replaced by an approved bill. The earliest movement is tomorrow.</p>
 <h3>What changes in a scenario?</h3><p>Apply the extra delay and percentage collected to each invoice. Deduct the one-time cost on the selected day. Any payment beyond the horizon drops out of this view.</p><p class="notice">This estimate excludes future sales and bills you haven’t entered. Saving a scenario stores assumptions only.</p>`,
    );
  }
  const fixed = (n) => (n / 100).toFixed(2);
  const formBottom = (label, extra = "") =>
    `<div class="formButtons">${extra}${action("close", "Cancel", "secondary")}<button type="submit" class="primary">${label}</button></div>`;
  function detail(id) {
    const r = record(id);
    if (!r) throw Error("Record unavailable. Reload your workspace.");
    const inv = r.kind === "invoice";
    const u = r.unusual,
      ratio = Math.round((100 * r.paid) / r.amount);
    const reason = !inv
      ? "Open bills use their due date or tomorrow, whichever is later."
      : r.late
        ? "Overdue invoices start seven days from today."
        : r.history_count >= 3
          ? `Median delay of ${r.lag_days} days from ${r.history_count} earlier payments. Earliest projection is tomorrow.`
          : "Less than three payments on file. Using the due date or tomorrow, whichever is later.";
    showPanel(
      (inv ? "Invoice " : "Expense ") + r.id,
      `<div class="rowBetween"><span class="eyebrow">${e(data.profile.name)}</span>${statusBadge(r)}</div>
 <div class="partyTitle">${e(r.party)}</div><p class="muted">${e([r.category, r.detail].filter(Boolean).join(" · "))}</p>
 <div class="linePair">Issued <b>${date(r.issued, true)}</b></div><div class="linePair">Due <b>${date(r.due, true)}${r.late ? ` · ${r.late} days overdue` : ""}</b></div>
 <div class="linePair">Total <b>${money(r.amount)}</b></div>
 <div class="balanceBox"><div class="rowBetween"><span>Remaining balance</span><strong>${money(r.balance)}</strong></div>
 <progress max="100" value="${ratio}" aria-label="Paid percentage"></progress><small>${money(r.paid)} paid · ${ratio}%</small></div>
 ${r.balance ? `<div class="notice"><b>Expected ${inv ? "receipt" : "payment"} on ${date(r.expected, true)}</b><p>${reason}</p>${r.links?.length ? `<p>${I("link-2")} Reviewed payout available for this invoice.</p>` : ""}</div>` : ""}
 ${u ? `<div class="notice caution"><b>Why this stands out</b><p>The typical ${e(r.category)} expense was ${money(u.median)} across ${u.samples} prior records. Its median absolute deviation was ${money(u.mad)}. Check this entry against the vendor’s receipt.</p></div>` : ""}
 ${receiptHistory(r)}
 <div class="formButtons">${action("print", I("printer") + "Print", "secondary")}${inv && r.balance ? action("reminder", I("mail") + "Reminder", "secondary", id) : ""}${r.balance ? action("settle", inv ? "Record receipt" : "Record payment", "primary", id) : ""}</div>`,
      "printable",
    );
  }
  function reminder(id) {
    const r = record(id);
    const message = `Subject: Invoice ${r.id} · ${money(r.balance)} remaining\n\nHi ${r.party},\n\nI’m following up on invoice ${r.id} for ${money(r.amount)}, due ${date(r.due, true)}. We have ${money(r.balance)} outstanding. Could you confirm the expected payment date?\n\nIf you’ve already paid, please share the reference so we can update our records.\n\nThank you,\n${data.profile.name}`;
    showPanel(
      "Payment reminder",
      `<p class="muted">Edit and copy this draft. PayoutLens doesn’t send email.</p><textarea id="reminder" aria-label="Reminder draft" rows="12">${e(message)}</textarea><div class="formButtons">${action("detail", "Back to invoice", "secondary", id)}${action("copy", I("copy") + "Copy draft", "primary")}</div>`,
    );
  }
  function settlement(id) {
    const r = record(id);
    showPanel(
      r.kind === "invoice" ? "Record receipt" : "Record payment",
      `<p>${e(r.party)} · ${e(id)}</p><p class="muted">${money(r.balance)} remaining. This updates your records only.</p>
 <form id="settleForm" data-key="${crypto.randomUUID()}" data-id="${e(id)}">
 ${r.links?.length ? `<label>Payment source<select name="payout"><option value="">Manual</option>${r.links.map((l) => option(l.id, `${l.id} · fee ${money(l.fee)} · net ${money(r.balance - l.fee)}`, "")).join("")}</select></label><p class="muted">Link a reviewed payout to book its full receipt and fee once.</p>` : ""}
 <div class="formGrid">${field("Amount ($)", "amount", fixed(r.balance), `inputmode="decimal" required`)}${field("Payment date", "paid_on", data.today, `min="${r.issued}" max="${data.today}" required`, "date")}</div>
 <label id="samePayment" class="checkline danger" hidden><input type="checkbox" name="verified">I checked the existing entry. This is a separate payment.</label>
 ${formBottom("Record payment")}</form>`,
    );
    const f = $("#settleForm");
    f.addEventListener("input", (ev) => {
      if (ev.target.name !== "verified") {
        f.elements.verified.checked = false;
        $("#samePayment").hidden = true;
      }
    });
    if (f.elements.payout)
      f.elements.payout.onchange = (ev) => {
        f.elements.amount.readOnly = !!ev.target.value;
        f.elements.amount.value = fixed(r.balance);
      };
  }
  function entry(kind) {
    const inv = kind === "invoice";
    const id = (inv ? "INV-" : "BILL-") + crypto.randomUUID().slice(0, 6).toUpperCase();
    showPanel(
      inv ? "New invoice" : "Add expense or bill",
      `<p class="muted">${e(data.profile.name)} · USD</p>
 <form id="recordForm" data-kind="${kind}">
 ${field(inv ? "Customer" : "Vendor", "party", "", 'required maxlength="85" autofocus')}
 <div class="formGrid">${field("Reference", "id", id, 'required maxlength="64"')}${field("Amount ($)", "amount", "", 'placeholder="0.00" inputmode="decimal" required')}</div>
 ${inv ? "" : `<label>Category<select name="category">${["Operations", "Software", "Payroll", "Marketing", "Travel", "Supplies", "Other"].map((k) => option(k, k, "Operations")).join("")}</select></label>`}
 <div class="formGrid">${field("Issue date", "issued", data.today, `max="${data.today}" required`, "date")}${field("Due date", "due", offset(data.today, inv ? 30 : 14), "required", "date")}</div>
 ${field("Description (optional)", "detail", "", 'maxlength="200"')}
 <label class="checkline"><input type="checkbox" name="paid">Fully paid on the issue date</label>
 <label class="checkline danger" id="similar" hidden><input type="checkbox" name="accept">I checked the matching expense. This is a separate purchase.</label>
 ${formBottom(inv ? "Save invoice" : "Save expense")}</form>`,
    );
  }
  function settings() {
    const p = data.profile;
    showPanel(
      "Business settings",
      `<form id="settingsForm" data-revision="${p.revision}">
 ${field("Business name", "name", p.name, 'maxlength="85" required')}
 <div class="formGrid">${field("Opening cash ($)", "opening", fixed(p.opening), "required")}${field("Minimum reserve ($)", "reserve", fixed(p.reserve), "required")}</div>
 <p class="muted">Opening cash is your starting balance before recorded payments. Changes affect all cash history. Figures use USD.</p>
 ${formBottom("Save settings")}</form><hr><div class="flex wrap">${exportBtn("all")}${action("activity", I("history") + "Activity", "secondary")}${book === "business" ? action("backup", I("cloud") + "Back up to S3", "secondary") : action("restoreDemo", I("refresh-cw") + "Reset demo", "secondary")}</div>
 <p class="muted">${book === "business" ? "Manual snapshots include all business entries, payments, settings, plans and activity. Configure the S3 bucket before use. Payouts sync separately." : "You're working in the demo. Switch to My workspace for separate records and optional S3 backup."}</p>`,
    );
  }
  function choice(cmd, icon, label, text, id = "") {
    return action(
      cmd,
      `<span class="disc sky">${I(icon)}</span><span><b>${e(label)}</b><small>${e(text)}</small></span>${I("chevron-right")}`,
      "task",
      id,
    );
  }
  function search() {
    showPanel(
      "Search",
      `<label class="localSearch global">${I("search")}<input id="quick" autofocus placeholder="Search pages, names, records or payouts" aria-label="Search workspace"></label><div id="matches"></div>`,
    );
    const q = $("#quick");
    q.focus();
    q.oninput = () => {
      const term = q.value.trim().toLowerCase();
      const pages = Object.entries(views)
        .filter(([k, [ic, t]]) => `${k} ${t}`.toLowerCase().includes(term))
        .map(([k, [ic, t]]) => choice("go", ic, t, "Page", k));
      if (term && "recurring bills schedule repeating expenses".includes(term))
        pages.push(choice("rules", "calendar-clock", "Recurring bills", "Manage schedules"));
      if (term && "assistant answer quality feedback evaluation".includes(term))
        pages.push(choice("quality", "list-checks", "Answer quality", "Ratings and regression checks"));
      const matches = term
        ? data.records
            .filter((r) =>
              `${r.party} ${r.id} ${r.detail} ${r.category || ""}`.toLowerCase().includes(term),
            )
            .slice(0, 10)
            .map((r) =>
              choice(
                "detail",
                r.kind === "invoice" ? "receipt-text" : "wallet",
                r.party,
                `${r.id} · ${money(r.amount)} · ${r.status}`,
                r.id,
              ),
            )
        : [];
      const payouts = term
        ? PL.getItems()
            .filter((a) => `${a.payout_id} ${a.name}`.toLowerCase().includes(term))
            .slice(0, 6)
            .map((a) =>
              choice("go", "scan-search", a.name, "Payout · " + a.payout_id, "payouts/" + a.payout_id),
            )
        : [];
      $("#matches").innerHTML =
        [...pages, ...matches, ...payouts].join("") ||
        empty("No matches", "Check the name or reference.");
    };
    q.oninput();
    q.onkeydown = (ev) => {
      if (ev.key === "Enter") $("#matches button")?.click();
    };
  }
  function assistant() {
    showPanel(
      "Ask PayoutLens",
      `<div class="notice"><b>${I("sparkles")} ${e(data.profile.name)}</b><p>Ask about cash, collections or spending. I’ll use your records and show the sources. Last ${days} days for cash activity.</p></div>
 <div class="qualityLink">${action("quality", I("list-checks") + "Answer quality")}</div><form id="assistantForm" class="inlineAsk"><input name="question" aria-label="Your question" placeholder="What would you like to check?" minlength="2" maxlength="320" required autofocus><button class="primary" aria-label="Ask">${I("arrow-right")}</button></form>
 <div id="questions">${["Who owes me money?", "What if customers pay 7 days late?", "Any unusual spending?", "What is my cash balance?", "What if we collect 80% of invoices?", "What if customers pay 7 days late and we pay a $500 bill on day 4?", "Which bank lines are unmatched?"].map((q) => action("query", q, "suggest", q)).join("")}</div><div id="reply" aria-live="polite"></div>`,
    );
  }
  async function answer(text) {
    const container = $("#reply");
    container.innerHTML = `<p class="muted">Checking records…</p>`;
    const ticket = crypto.randomUUID();
    container.dataset.ticket = ticket;
    const result = await api(root() + "/ask", "POST", { question: text, days });
    if (!container.isConnected || ticket !== container.dataset.ticket) return;
    container.innerHTML = `<div class="answerBlock"><b>${result.clarification ? "Check the assumptions" : "From your records"}</b><p>${e(result.text)}</p>
 ${result.route ? anchor(result.route, "View " + views[result.route.split("?")[0]][1] + I("arrow-right")) : ""}</div>
 ${toolTrace(result)}
 ${flows.rating(result.ticket)}
 ${result.ids
   .map((id) => {
     const r = record(id);
     return r
       ? choice(
           "detail",
           r.kind === "invoice" ? "receipt-text" : "wallet",
           `${id} · ${r.party}`,
           money(r.balance || r.amount),
           id,
         )
       : "";
   })
   .join("")}
 ${result.draft ? `<div class="notice"><b>Local AI explanation</b><p>${e(result.draft.explanation)} ${e(result.draft.citations.join(", "))}</p></div>` : ""}
 ${
   result.sources.length
     ? `<details><summary>Sources and method</summary><p class="muted">${e(result.retrieval)} · ${e(result.generation)}</p>
 ${result.sources.map((d) => `<div class="sourceNote"><a href="${e(d.url)}" target="_blank" rel="noopener">${e(d.id)} · ${e(d.title)}${I("arrow-up-right")}</a><p>${e(d.passage)}</p></div>`).join("")}</details>`
     : ""
 }`;
  }
  async function command(cmd, id, btn) {
    switch (cmd) {
      case "performance":
        document.body.classList.remove("menuOpen");
        return PLTraffic.open(showPanel, api);
      case "menu":
        document.body.classList.toggle("menuOpen");
        break;
      case "close":
        sheet.close();
        break;
      case "go":
        navigate(id);
        break;
      default:
        return extraCommand(cmd, id, btn);
      case "switch":
        if (account.temporary) return accountPanel();
        showPanel(
          "Choose workspace",
          choice(
            "book",
            "briefcase-business",
            "Demo business",
            "Explore a year of synthetic entries.",
            "demo",
          ) +
            choice(
              "book",
              "building-2",
              "My workspace",
              "Use your own invoices and expenses.",
              "business",
            ) +
            '<p class="muted">The payout review queue includes both examples and imports. Links to invoices stay within the matching workspace.</p>',
        );
        break;
      case "book":
        localStorage.setItem("pl-book", id);
        book = id;
        plan = {};
        allDays = false;
        navigate("overview");
        break;
      case "settings":
        if (account.role === "viewer" || account.role === "bookkeeper") return accountPanel();
        settings();
        break;
      case "restoreDemo":
        showPanel(
          "Reset demo data?",
          `<p>This resets practice entries, bank matches, schedules, ratings and plans to a fresh demo dated today. Payout reviews and My workspace stay unchanged.</p><form id="resetForm">${formBottom("Reset demo")}</form>`,
        );
        break;
      case "activity":
        showPanel(
          "Recent activity",
          data.activity
            .map(
              (row) =>
                `<div class="linePair"><span><b>${e(row.record || "Workspace")}</b> ${e(row.description)}<small>${e(new Date(row.stamp).toLocaleString())}</small></span><small>#${row.revision}</small></div>`,
            )
            .join("") || empty("No changes yet"),
        );
        break;
      case "backup":
        showPanel(
          "Back up business",
          `<p>Create a new private snapshot of ${e(data.profile.name)} in the configured S3 bucket. It includes the full business ledger, settings, activity and saved plans. Payouts use a separate queue.</p><form id="backupForm">${formBottom("Upload snapshot")}</form>`,
        );
        break;
      case "alerts":
        return flows.openBell(todo);
      case "search":
        search();
        break;
      case "assistant":
        assistant();
        break;
      case "risk":
        await riskPanel();
        break;
      case "query":
        $("#assistantForm input").value = id;
        $("#assistantForm").requestSubmit();
        break;
      case "chart":
        chartMode = id;
        draw();
        break;
      case "filter":
        navigate(route + (id === "all" ? "" : "?filter=" + id));
        break;
      case "sort":
        state.set("desc", (state.get("sort") || "due") === id && state.get("desc") !== "1" ? "1" : "0");
        state.set("sort", id);
        renderRows();
        break;
      case "more":
        shown += 30;
        renderRows();
        break;
      case "detail":
        detail(id);
        break;
      case "print":
        window.print();
        break;
      case "reminder":
        reminder(id);
        break;
      case "copy":
        try {
          await navigator.clipboard.writeText($("#reminder").value);
          btn.textContent = "Copied";
        } catch {
          $("#reminder").select();
          btn.textContent = "Use Ctrl+C";
        }
        break;
      case "settle":
        settlement(id);
        break;
      case "create":
        showPanel(
          "Create",
          choice(
            "scan",
            "scan-line",
            "Scan a receipt",
            "Read the total and suggest an expense category.",
          ) +
            choice("invoice", "receipt-text", "Invoice", "Track money a customer owes you.") +
            choice("expense", "wallet", "Expense or bill", "Record a purchase or a future payment.") +
            choice(
              "payout",
              "scan-search",
              "Payout review",
              "Import a file, enter a payout or use a sandbox.",
            ),
        );
        break;
      case "invoice":
      case "expense":
        entry(cmd);
        break;
      case "payout":
        sheet.close();
        history.pushState(null, "", "#payouts");
        await start();
        $("#create").click();
        break;
      case "savePlan":
        if (!readPlan()) return;
        showPanel(
          "Save scenario",
          `<p class="muted">Recalculate these assumptions whenever the books change.</p><form id="planForm">${field("Scenario name", "name", "", 'placeholder="Delayed collections" required maxlength="85" autofocus')}${formBottom("Save scenario")}</form>`,
        );
        break;
      case "reset":
        plan = { ...defaults(), days: plan.days, delay: 0 };
        draw();
        break;
      case "method":
        method();
        break;
      case "day":
        dayPanel(Number(id));
        break;
      case "daily":
        allDays = !allDays;
        schedule();
        break;
    }
  }
  document.addEventListener("click", (ev) => {
    const fileLink = ev.target.closest('a[href^="/api/"]');
    if (fileLink && window.account) {
      const target = new URL(fileLink.href);
      target.searchParams.set("pl_company", account.org);
      fileLink.href = target.href;
    }
    const a = ev.target.closest('a[href^="#"]');
    if (a && !ev.ctrlKey && !ev.metaKey) {
      ev.preventDefault();
      navigate(a.getAttribute("href").slice(1));
      return;
    }
    const button = ev.target.closest("[data-cmd]");
    if (button && data) command(button.dataset.cmd, button.dataset.id, button).catch(fail);
  });
  document.addEventListener("keydown", (ev) => {
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k" && data && !$("dialog[open]")) {
      ev.preventDefault();
      search();
    }
    if (ev.key === "Escape") document.body.classList.remove("menuOpen");
  });
  stage.addEventListener("change", (ev) => {
    if (ev.target.id === "duration") {
      days = Number(ev.target.value);
      localStorage.setItem("pl-days", days);
      start().catch(fail);
    }
  });
  stage.addEventListener("input", (ev) => {
    if (ev.target.id === "lookup") {
      shown = 30;
      renderRows();
    }
  });
  sheet.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const form = ev.target;
    if (form.dataset.busy) return;
    const fields = Object.fromEntries(new FormData(form)),
      btn = form.querySelector('button[type="submit"]') || form.querySelector("button");
    form.dataset.busy = "1";
    btn.disabled = true;
    const error = $("#sheet .error");
    error.hidden = true;
    try {
      switch (form.getAttribute("id")) {
        default:
          await extraSubmit(form, fields);
          break;
        case "recordForm": {
          const { party, id, amount, category, detail: description, issued, due } = fields;
          await api(root() + "/records", "POST", {
            id: id.trim(),
            kind: form.dataset.kind,
            party: party.trim(),
            issued,
            due,
            amount: cents(amount),
            category: category || null,
            detail: description,
            paid: !!fields.paid,
            accept_similar: !!fields.accept,
          });
          await changed("Saved " + id.trim());
          if (record(id.trim())) detail(id.trim());
          break;
        }
        case "settleForm":
          await api(root() + "/records/" + form.dataset.id + "/payments", "POST", {
            key: form.dataset.key,
            amount: cents(fields.amount),
            paid_on: fields.paid_on,
            payout: fields.payout || null,
            confirm_revision: fields.verified ? data.profile.revision : null,
          });
          await changed("Payment recorded. Cash and open balances updated.");
          break;
        case "settingsForm": {
          const s = fields.opening.trim();
          await api(root() + "/settings", "PUT", {
            name: fields.name.trim(),
            opening: s.startsWith("-") ? -cents(s.slice(1)) : cents(s),
            reserve: cents(fields.reserve),
            revision: +form.dataset.revision,
          });
          await changed("Business settings saved.");
          break;
        }
        case "assistantForm":
          await answer(fields.question.trim());
          break;
        case "planForm":
          await api(root() + "/plans", "POST", { name: fields.name.trim(), assumptions: plan });
          await changed("Scenario saved.");
          break;
        case "resetForm":
          plan = {};
          days = 30;
          localStorage.setItem("pl-days", days);
          await api(root() + "/reset-demo", "POST", {
            revision: data.profile.revision,
            confirmation: "RESET DEMO",
          });
          navigate("overview");
          notify("Practice data reset.");
          break;
        case "backupForm": {
          const r = await api(root() + "/snapshot", "POST");
          showPanel(
            "Snapshot verified",
            `<p>Business revision ${r.revision} was saved and checked in S3.</p><p class="muted">${e(r.key)}</p>`,
          );
          break;
        }
      }
    } catch (err) {
      if (
        ["recordForm", "scanForm"].includes(form.getAttribute("id")) &&
        err.message.includes("Possible duplicate")
      )
        $("#similar").hidden = false;
      if (form.id === "settleForm" && err.message.includes("Possible duplicate payment"))
        $("#samePayment").hidden = false;
      if (form.getAttribute("id") === "assistantForm" && $("#reply")) $("#reply").textContent = "";
      fail(err);
    } finally {
      delete form.dataset.busy;
      btn.disabled = false;
    }
  });

  window.addEventListener("hashchange", () => start().catch(fail));
  window.addEventListener("payout-changed", () => {
    if (data)
      refresh()
        .then((ok) => {
          if (ok) draw();
        })
        .catch(fail);
  });
  const flows = window.buildWorkflows({
    root,
    getData: () => data,
    stage,
    sheet,
    action,
    choice,
    title,
    showPanel,
    formBottom,
    field,
    option,
    empty,
    date,
    offset,
    fixed,
    changed,
    fail,
    detail,
    navigate,
  });
  const updateReminders = () => {
    if (data && !document.hidden && !account.temporary) flows.reminders().catch(() => {});
  };
  setInterval(updateReminders, 60000);
  document.addEventListener("visibilitychange", updateReminders);
  start().catch((err) => {
    stage.textContent = "Unable to load the workspace. " + err.message + " ";
    const retry = document.createElement("button");
    retry.className = "secondary";
    retry.textContent = "Try again";
    retry.onclick = () => location.reload();
    stage.appendChild(retry);
  });
  async function riskPanel() {
    showPanel(
      "Late payment risk",
      '<div id="riskPanel" aria-live="polite"><p class="muted">Checking payment history…</p></div>',
    );
    const target = $("#riskPanel");
    const r = await api(root() + "/collection-risk");
    if (!target.isConnected) return;
    if (r.revision !== data.profile.revision) {
      if (!(await refresh())) return;
      draw();
      if (!target.isConnected) return;
    }
    if (!r.available) {
      target.innerHTML =
        empty(
          "More payment history needed",
          "At least 40 earlier examples, 10 later examples and enough late and on-time payments are needed. Each example needs three prior payments for that customer.",
        ) + `<p class="muted">Eligible settled invoices so far · ${r.eligible}</p>`;
      return;
    }
    const m = r.metrics;
    target.innerHTML = `<div class="notice"><b>${book === "demo" ? "Synthetic data · " : ""}Risk of payment more than 3 days late</b><p>Estimates at issue time for outstanding invoices that aren’t overdue. Select an invoice for details. Scores never change your forecast.</p></div>
 <details id="evaluation"><summary>How well did the model perform?</summary>
 <p>Logistic regression uses two inputs from up to 12 prior payments by that customer. They are the fraction over three days late and the average delay, capped at 30 days per payment.</p>
 <p>We trained on ${m.train} invoices settled before ${date(m.cutoff, true)} and tested on ${m.test} settled invoices issued from that date onward. The baseline gives every invoice the same historical late rate.</p>
 <div class="linePair">Model Brier score <b>${m.brier.toFixed(4)}</b></div><div class="linePair">Baseline Brier score <b>${m.baseline.toFixed(4)}</b></div>
 <p class="muted">Lower scores mean smaller squared probability errors. This small check covers settled invoices only. Predictions can be unreliable, especially for new customers.</p></details>
 <div class="rankings">${
   r.scores
     .map((x) => {
       const row = record(x.id);
       if (!row) return "";
       return action(
         "detail",
         `<span class="rowBetween"><b>${e(row.party)} · ${money(row.balance)}</b><strong>${x.score}%</strong></span>
  <progress max="100" value="${x.score}" aria-label="Model score ${x.score}%"></progress><small>${e(x.id)} · ${x.delayed} of ${x.prior} past payments over 3 days late · ${x.mean_days} days average delay</small>`,
         "riskScore",
         x.id,
       );
     })
     .join("") ||
   empty("No eligible invoices", "Current invoices need at least three previous payments at issue time.")
 }</div>`;
  }
  async function accountPanel() {
    const a = window.account;
    if (a.temporary) {
      showPanel(
        "Interview demo",
        `<div class="notice">This browser has a separate set of sample records. Sessions last up to one hour and may disappear when the server restarts. Use fictional data only.</div>
      ${choice("go", "chart-no-axes-combined", "Try a cash recovery", "See what an early payment would change.", "planner?delay=7")}
      ${choice("scan", "receipt", "Read the sample receipt", "Check the detected amount before saving.")}
      ${choice("restoreDemo", "refresh-cw", "Reset practice data", "Start over with the original sample ledger.")}
      ${choice("logout", "undo-2", "Start a fresh session", "Clear all of this session’s changes.")}`,
      );
      return;
    }
    showPanel(
      "Account & access",
      `<div class="notice"><b>${e(a.username)} · ${e(a.role)}</b><p>${e(a.title)}</p></div>
    ${
      a.role === "owner"
        ? `<div class="rowBetween"><h3>Companies</h3>${action("addOrg", I("plus") + "Add company")}</div>
     ${a.companies.map((org) => choice("org", org.id === a.org ? "circle-check" : "building-2", org.title, org.id === a.org ? "Currently open" : "Switch company", org.id)).join("")}
     <div class="rowBetween"><h3>Team in this company</h3>${action("member", I("plus") + "Add member")}</div>
     <div id="staffList">Loading…</div>`
        : "<p>Your access is limited to this company. Contact the owner for changes.</p>"
    }
    <div class="formButtons">${action("logout", "Sign out", "secondary")}</div>`,
    );
    if (a.role === "owner") {
      const target = $("#staffList"),
        members = await api("/api/access/team");
      target.innerHTML =
        members
          .map(
            (m) =>
              `<div class="linePair"><span>${e(m.name)}<small>${e(m.role)}</small></span>${m.active ? action("revoke", "Revoke access", "blueLink", m.name) : "<small>Revoked</small>"}</div>`,
          )
          .join("") || '<p class="muted">Only the owner has access.</p>';
    }
  }
  function adjustment(token) {
    const r = data.records.find((x) => x.payments.some((p) => p.token === token));
    if (!r) throw Error("Refresh to see the current payment.");
    const p = r.payments.find((x) => x.token === token);
    const delta = (r.kind === "invoice" ? -1 : 1) * (p.amount - p.fee);
    showPanel(
      "Reverse an incorrect entry",
      `<div class="notice caution"><b>${e(r.party)} · ${money(p.amount)}</b><p>This correction restates the original payment date${p.fee ? " and its processing fee" : ""}. The receipt and reason remain in the history. No bank refund is issued.</p></div>
    <div class="linePair">Cash change <b>${nameCash(delta)}</b></div>
    <div class="linePair">New open balance <b>${money(r.balance + p.amount)}</b></div>
    <form id="undoForm" data-id="${e(r.id)}" data-token="${e(token)}" data-key="${crypto.randomUUID()}">
     ${field("Reason for correction", "reason", "", "required minlength='4' maxlength='120' placeholder='For example, payment entered twice'")}
     ${formBottom("Confirm reversal")}</form>`,
    );
  }
  function receiptHistory(r) {
    const canUndo = account.role === "owner" || account.temporary;
    return `${r.receipt ? `<details class="imageReview"><summary>View saved receipt</summary><img alt="Saved receipt" src="${root()}/receipts/${e(r.id)}/image?pl_company=${account.org}"></details>` : ""}
   ${r.payments.length || r.reversed?.length ? "<h3>Payment history</h3>" : ""}
   ${r.payments.map((p) => `<div class="linePair"><span>${date(p.paid_on, true)}${p.payout ? `<small>${anchor("payouts/" + p.payout, e(p.payout))} · ${money(p.fee)} fee</small>` : ""}</span><b>${money(p.amount)}</b>${canUndo ? action("reverse", "Reverse", "blueLink", p.token) : ""}</div>`).join("")}
   ${(r.reversed || [])
     .map(
       (p) => `<div class="notice"><b>Reversed · ${money(p.amount)} · ${date(p.paid_on, true)}</b>
   <p>${e(p.correction.reason)}</p>${p.payout ? `<small>${e(p.payout)} · ${money(p.fee)} fee reversed</small><br>` : ""}
   <small>Corrected by ${e(p.correction.username)} · ${e(new Date(p.correction.stamp).toLocaleString())}</small></div>`,
     )
     .join("")}`;
  }
  let previewFile = null,
    previewURL = null,
    recoveryState = null;
  function clearFile() {
    if (previewURL) URL.revokeObjectURL(previewURL);
    previewURL = null;
    previewFile = null;
  }
  sheet.addEventListener("close", clearFile);
  function scanner() {
    clearFile();
    showPanel(
      "Scan a receipt",
      `<div class="notice"><b>${I("scan-line")} Check the details before saving</b><p>${account.temporary ? "The public demo uses a synthetic receipt. Custom uploads are available in the local app." : "OCR runs on the app server. The image is saved only when you approve the expense."}</p></div>
     ${account.temporary ? "" : '<label class="picker">Choose a JPEG or PNG up to 4 MiB<input id="photo" type="file" accept="image/png,image/jpeg"></label>'}
     ${choice("exampleScan", "receipt-text", "Scan an example", "Harbor Office Supplies · USD")}
     ${action("expense", "Enter an expense manually", "blueLink")}`,
    );
    if ($("#photo"))
      $("#photo").onchange = (ev) => {
        const file = ev.target.files[0];
        if (file) scan(file).catch(fail);
      };
  }
  async function scan(file) {
    clearFile();
    previewFile = file;
    if (file && file.size > 4194304) throw Error("Please use an image under 4 MiB.");
    const body = new FormData();
    if (file) {
      body.append("file", file);
      previewURL = URL.createObjectURL(file);
    }
    const url = previewURL || root() + "/receipts/sample.jpg?pl_company=" + account.org;
    showPanel(
      "Reading receipt",
      `<div id="recognizing" class="blank">${I("scan-line")}Reading the vendor, purchase date and total…</div>${action("scan", "Back")}`,
    );
    const placeholder = $("#recognizing");
    const r = await api(
      root() + "/receipts/" + (file ? "scan" : "example"),
      "POST",
      file ? body : undefined,
    );
    if (!placeholder.isConnected || !sheet.open) return;
    const reference = "EXP-" + crypto.randomUUID().slice(0, 7).toUpperCase();
    showPanel(
      "Review scanned expense",
      `<div class="receiptGrid"><div><div class="imageReview"><img src="${e(url)}" alt="Original receipt"></div>
    <details><summary>Show extracted text</summary><pre>${e(r.text || "Unable to extract text.")}</pre></details>
    <p class="muted">${r.cue ? "Suggested " + e(r.category) + " from “" + e(r.cue) + "”." : "No category matched. Choose one manually."}</p></div>
    <form id="scanForm">
    ${r.warnings.length ? `<div class="notice caution">${e(r.warnings.join(" "))}</div>` : ""}
    ${field("Vendor", "party", r.party, "maxlength='85' required")}${field("Reference", "id", reference, "maxlength='64' required")}
    <div class="formGrid">${field("USD total", "amount", r.amount ? fixed(r.amount) : "", "inputmode='decimal' required")}${field("Purchase date", "issued", r.issued || "", `max="${data.today}" required`, "date")}</div>
    <label>Category<select name="category">${["Operations", "Software", "Payroll", "Marketing", "Travel", "Supplies", "Other"].map((k) => option(k, k, r.category)).join("")}</select></label>
    <label class="checkline"><input name="paid" type="checkbox" checked>Paid on the purchase date</label>
    <label class="checkline"><input name="checked" required type="checkbox">I checked the vendor, USD total and date.</label>
    <label class="checkline" id="similar" hidden><input type="checkbox" name="accept">I verified this is a separate expense.</label>
    ${formBottom("Save expense")}</form></div>`,
      "wideSheet",
    );
  }
  async function recovery(id, amount) {
    if (!readPlan()) throw Error("Check the extra cost and date.");
    if (!sheet.open)
      showPanel(
        "Cash recovery",
        `<div id="cashChoices"><p>Comparing open invoices…</p></div>`,
        "recoverySheet",
      );
    const target = $("#cashChoices");
    if (!target) return;
    const ticket = crypto.randomUUID();
    target.dataset.ticket = ticket;
    if ($("#recoveryActions")) $("#recoveryActions").hidden = true;
    const result = await api(root() + "/recovery", "POST", {
      scenario: plan,
      revision: data.profile.revision,
      ...(id ? { invoice: id } : {}),
      ...(amount ? { amount } : {}),
    });
    if (!target.isConnected || !sheet.open || target.dataset.ticket !== ticket) return;
    recoveryState = result;
    const r = record(result.selected);
    if (!result.simulation || !r) {
      target.innerHTML = empty(
        "No early receipt improves the low",
        "Try a different horizon or review the upcoming bills.",
      );
      return;
    }
    const before = result.original,
      after = result.simulation,
      margin = after.lowest.cash - after.reserve;
    const scenarios = [0, 100000, 200000, 300000].filter((v) => v <= r.balance);
    const rows = result.options;
    target.innerHTML = `<p class="muted">Preview only · ${plan.days} days · ${plan.collection}% collected · ${plan.delay} extra days${plan.extra ? " · " + money(plan.extra) + " on day " + plan.extra_day : ""}</p>
    <div class="formGrid compareCash"><div><small>Current low</small><strong>${money(before.lowest.cash)}</strong><small>${date(before.lowest.date, true)}</small></div><div class="${margin < 0 ? "short" : "sufficient"}"><small>With early receipt</small><strong>${money(after.lowest.cash)}</strong><small>${margin === 0 ? "Exactly at reserve" : money(Math.abs(margin)) + (margin < 0 ? " below reserve" : " above reserve")}</small></div></div>
    <form id="tryForm"><label>Invoice to follow up<select id="pickInvoice" name="invoice">${rows.map((x) => option(x.id, x.party + " · " + money(x.balance) + " · " + x.id, r.id)).join("")}</select></label>
    <div class="tryAmount">${field("What if they pay this much today?", "amount", fixed(result.amount), "required inputmode='decimal'")}<button type="submit" class="primary">Simulate</button></div>
    <div class="chips">${scenarios
      .filter(Boolean)
      .map((v) => action("amountTry", money(v), result.amount === v ? "on" : "", v))
      .join(
        "",
      )}${result.minimum ? action("amountTry", "Minimum " + money(result.minimum), "", result.minimum) : ""}</div></form>
    <div class="notice ${margin < 0 ? "caution" : ""}"><b>${result.minimum ? "At least " + money(result.minimum) + " today covers the shortfall." : result.gap ? "This invoice alone cannot close the gap." : "The current projection already covers the reserve."}</b>
    <p>${e(r.party)} ${r.late ? "is " + r.late + " days overdue." : "has an invoice due " + date(r.due) + "."} The remaining ${money(result.remaining)} stays on the invoice. Only that balance enters the later projection.</p></div>
    <details><summary>How were the invoices ranked?</summary><p class="muted">Compare the remaining shortfall if each invoice is paid in full today. Ties favor longer overdue balances, shorter historical delays and earlier expected settlement dates. Considered ${result.considered} of ${result.total} open invoices. Payments are hypothetical.</p>${rows
      .slice(0, 5)
      .map(
        (x) =>
          `<div class="linePair"><span>${e(x.party)}<small>${e(x.id)} · expected ${date(x.expected)} · ${x.lag_days === null ? "Limited history" : x.lag_days + "d median delay over " + x.history_count + " invoices"}</small></span><b>${x.remaining_gap ? money(x.remaining_gap) + " short" : "Covered"}</b></div>`,
      )
      .join("")}</details>
    <div id="recoveryActions" class="formButtons">${action("detail", "Open invoice", "secondary", r.id)}${action("reminder", "Draft reminder", "secondary", r.id)}${action("applyReceipt", "Record actual receipt", "primary", r.id)}</div>`;
    $("#pickInvoice").onchange = (ev) => recovery(ev.target.value).catch(fail);
    $("#tryForm [name=amount]").oninput = () => {
      $("#recoveryActions").hidden = true;
    };
  }
  async function extraCommand(cmd, id, btn) {
    switch (cmd) {
      default:
        return flows.command(cmd, id, btn);
      case "account":
        return accountPanel();
      case "logout":
        await api("/api/access/logout", "POST");
        localStorage.removeItem("pl-book");
        location.replace("/");
        return;
      case "org":
        if (account.org === id) {
          sheet.close();
          return;
        }
        await api("/api/access/switch", "POST", { id });
        localStorage.setItem("pl-book", "business");
        location.replace("/");
        return;
      case "member":
        showPanel(
          "Add a team member",
          `<p class="muted">Access is limited to ${e(account.title)}. Viewers can inspect reports and run scenarios. Bookkeepers can also record payments and expenses.</p>
       <form id="memberForm">${field("Username", "username", "", "required minlength='3' maxlength='40' autocomplete='off'")}${field("Password", "password", "", "required minlength='12' maxlength='128' autocomplete='new-password' placeholder='At least 12 characters'", "password")}
       <label>Role<select name="role"><option value="viewer">Viewer</option><option value="bookkeeper">Bookkeeper</option></select></label>${formBottom("Create account")}</form>`,
        );
        return;
      case "addOrg":
        showPanel(
          "Create a company",
          `<p class="muted">Your new company will have separate invoices, payouts and team members.</p><form id="orgForm">${field("Company name", "title", "", "required maxlength='60'")}${formBottom("Create & switch")}</form>`,
        );
        return;
      case "revoke":
        showPanel(
          "Revoke access",
          `<p>${e(id)} will be signed out. All records will remain in this company.</p><form id="revokeForm" data-id="${e(id)}">${formBottom("Revoke access")}</form>`,
        );
        return;
      case "scan":
        return scanner();
      case "exampleScan":
        return scan(null);
      case "reverse":
        return adjustment(id);
      case "recover":
        return recovery();
      case "amountTry":
        return recovery(recoveryState.selected, +id);
      case "applyReceipt":
        settlement(id);
        $("#settleForm [name=amount]").value = fixed(recoveryState.amount);
        $("#settleForm").insertAdjacentHTML(
          "afterbegin",
          '<label class="checkline"><input type="checkbox" required>I verified that the customer has actually paid.</label>',
        );
        return;
    }
  }
  async function extraSubmit(form, fields) {
    const id = form.dataset.id;
    switch (form.getAttribute("id")) {
      default:
        return flows.submit(form, fields);
      case "memberForm":
        await api("/api/access/team", "POST", fields);
        return accountPanel();
      case "orgForm": {
        const org = await api("/api/access/companies", "POST", fields);
        return extraCommand("org", org.id);
      }
      case "revokeForm":
        await api("/api/access/team/" + encodeURIComponent(id), "DELETE");
        return accountPanel();
      case "tryForm": {
        const amount = cents(fields.amount);
        if (!amount) throw Error("Enter a positive receipt.");
        return recovery(fields.invoice, amount);
      }
      case "undoForm":
        await api(root() + "/records/" + id + "/reverse", "POST", {
          key: form.dataset.key,
          token: form.dataset.token,
          reason: fields.reason.trim(),
          revision: data.profile.revision,
        });
        await changed("Correction saved. Balances recalculated.");
        detail(id);
        return;
      case "scanForm": {
        const row = {
          id: fields.id.trim(),
          kind: "expense",
          party: fields.party.trim(),
          amount: cents(fields.amount),
          category: fields.category,
          issued: fields.issued,
          due: fields.issued,
          paid: !!fields.paid,
          accept_similar: !!fields.accept,
          detail: "Scanned receipt",
        };
        const fd = new FormData();
        fd.append("record", JSON.stringify(row));
        fd.append("approved", String(!!fields.checked));
        if (previewFile) fd.append("file", previewFile);
        else fd.append("example", "true");
        await api(root() + "/receipts/save", "POST", fd);
        await changed("Receipt saved.");
        detail(row.id);
        return;
      }
    }
  }
  function toolTrace(result) {
    if (!result.tool) return "";
    const t = result.tool,
      a = t.arguments;
    return `<details class="traceDetails"><summary>Check forecast inputs</summary><div class="linePair">Read-only tool <b>${e(t.name)}</b></div><div class="linePair">Projection <b>${a.days} days</b></div>
    <div class="linePair">Collections <b>${a.collection}% · ${a.delay} days late</b></div><div class="linePair">Extra cost <b>${a.extra ? money(a.extra) + " · day " + a.extra_day : "None"}</b></div><p class="muted">${e(t.method)}</p></details>`;
  }
})();
