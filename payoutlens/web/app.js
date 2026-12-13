(() => {
  "use strict";
  const $ = (sel) => document.querySelector(sel),
    $$ = (sel) => [...document.querySelectorAll(sel)];
  const esc = (s) =>
    String(s ?? "").replace(
      /[&<>"']/g,
      (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
    );
  const money = (n) => (n / 100).toLocaleString("en-US", { style: "currency", currency: "USD" });
  const date = (s) => new Date(s).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  const fallback = {
    fee: "percent",
    card: "credit-card",
    bank: "landmark",
    book: "book-open",
    close: "x",
    alert: "triangle-alert",
    edit: "square-pen",
    trace: "table-2",
    stars: "sparkles",
    time: "history",
    arrow: "arrow-up-right",
  };
  const icon = (n) => window.drawSymbol(fallback[n] || n);
  $$("[data-icon]").forEach((node) => (node.innerHTML = icon(node.dataset.icon)));
  const stateLabels = {
    open: "Open",
    follow_up: "Needs follow-up",
    reviewed: "Reviewed",
    created: "Created",
  };
  const originLabels = {
    csv: "CSV import",
    json: "JSON import",
    sample: "Example",
    entry: "Manual / API",
    sandbox: "Sandbox",
  };
  const badge = (s, t) =>
    `<span class="badge ${s}">${icon(s === "clear" ? "check" : s === "review" ? "alert" : "info")}${esc(t)}</span>`;
  let items = [],
    current = null,
    simulation = null,
    tab = "trace",
    mode = "manual",
    health = {},
    storage = {},
    seq = 0;
  const active = () => simulation || current;
  const base = () => `/api/payouts/${current.payout.payout_id}`;
  let timer;
  function notify(msg) {
    clearTimeout(timer);
    $("#toast").textContent = msg;
    $("#toast").hidden = false;
    timer = setTimeout(() => ($("#toast").hidden = true), 3700);
  }
  // One in-memory response per tab. The server reauthorizes and checks the
  // financial revision before every reuse, including back/forward navigation.
  let lastDashboard;
  async function api(path, method = "GET", data) {
    const opt = { method };
    if (data instanceof FormData) opt.body = data;
    else if (data !== undefined) {
      opt.headers = { "Content-Type": "application/json" };
      opt.body = JSON.stringify(data);
    }
    if (window.account) opt.headers = { ...(opt.headers || {}), "X-PL-Company": account.org };
    const key =
      method === "GET" && path.includes("/dashboard?") && window.account
        ? account.org + "|" + path
        : null;
    const cached = key && lastDashboard?.key === key ? lastDashboard : null;
    if (cached) opt.headers["If-None-Match"] = cached.etag;
    const r = await fetch(path, opt);
    if (r.status === 304 && cached) return cached.body;
    if (r.status === 401 && window.account) {
      location.replace("/");
      throw Error("Session expired.");
    }
    const body = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(body.detail || `Request failed (${r.status}).`);
    const etag = r.headers.get("ETag");
    if (key && etag && body.profile) lastDashboard = { key, etag, body };
    return body;
  }
  function listen(sel, event, fn) {
    $(sel).addEventListener(event, async (e) => {
      try {
        await fn(e);
      } catch (err) {
        notify(err.message);
      }
    });
  }
  function showError(form, e) {
    const box = form.querySelector(".error");
    box.textContent = e.message;
    box.hidden = false;
    box.scrollIntoView({ block: "nearest" });
  }
  function drawQueue() {
    const q = $("#search").value.toLowerCase().trim(),
      f = $("#filter").value;
    const visible = items.filter(
      (i) =>
        (i.name + " " + i.payout_id).toLowerCase().includes(q) &&
        (!f ||
          i.state === f ||
          i.finding === f ||
          i.origin === f ||
          (f === "mine" && i.origin !== "sample")),
    );
    $("#total").textContent = visible.length;
    $("#queue").innerHTML =
      visible
        .map(
          (
            i,
          ) => `<button class="case" data-pid="${i.payout_id}" aria-current="${i.payout_id === current?.payout.payout_id}">
   <span class="caseLine"><i class="dot ${i.finding}"></i><b>${esc(i.name)}</b></span>
   <span class="caseLine"><sub>${i.state === "reviewed" ? "✓ " : ""}${esc(i.payout_id)}</sub><strong>${money(i.bank_cents)}</strong></span></button>`,
        )
        .join("") || '<p class="muted">No matching payouts.</p>';
  }
  async function choose(id, preloaded) {
    const n = ++seq;
    const value = preloaded || (await api("/api/payouts/" + id));
    if (n !== seq) return;
    current = value;
    simulation = null;
    tab = "trace";
    render();
    drawQueue();
    $("#queue [aria-current=true]")?.scrollIntoView({ block: "nearest", inline: "nearest" });
    if (!$("#payoutView").hidden) history.replaceState(null, "", "#payouts/" + id);
  }
  async function refreshList() {
    items = (await api("/api/payouts")).items;
    drawQueue();
  }
  listen("#queue", "click", (e) => {
    const b = e.target.closest("[data-pid]");
    if (b) return choose(b.dataset.pid);
  });
  listen("#filter", "change", drawQueue);
  listen("#search", "input", drawQueue);
  function metric(symbol, label, n, foot) {
    return `<div class="metric"><div class="metricTitle">${icon(symbol)}${label}</div><div class="money">${money(n)}</div>${foot}</div>`;
  }
  function render() {
    const { payout: p, result: r } = active(),
      meta = current.meta;
    const flagged = r.repeated.length > 0;
    const previewIds = new Set(r.repeated.flatMap((g) => g.docs));
    const first = [...p.documents]
      .reverse()
      .find((d) => d.kind === "Sales receipt" && previewIds.has(d.id));
    const cash = r.cash_difference,
      delta = r.sales_difference;
    const salesFlag = flagged
      ? badge("review", delta ? `${money(r.possible_extra)} possible extra` : "Check order IDs")
      : r.unlinked.length || r.partial.length || r.missing.length
        ? badge("unknown", "Check references")
        : badge("clear", "Orders match");
    $("#main").innerHTML = `
   <div class="mainTop flex">
    <div class="heading"><div class="kicker"><code>${esc(p.payout_id)}</code> · ${originLabels[meta.origin]} <span class="tag">${stateLabels[meta.state]}</span></div><h1>${esc(p.name)}</h1></div>
    <div class="flex">${simulation ? "" : `<a href="${base()}/report.csv" download class="secondary">${icon("download")}Export CSV</a><button class="primary" id="review">${icon("edit")}Review</button>`}</div>
   </div>
   ${simulation ? `<div class="banner preview"><b>What if ${esc(simulation.omitted)} were omitted?</b><button id="reset" class="secondary right">Restore original</button></div>` : ""}
   <div class="metrics">
    ${metric("card", "Gross charges", r.gross, `<small>${p.charges.length} processor charge${p.charges.length === 1 ? "" : "s"}</small>`)}
    ${metric("fee", "Processing fees", r.fees, `<small>${money(r.net)} expected</small>`)}
    ${metric("bank", "Bank deposit", r.bank, cash ? badge("review", money(cash) + " gap") : badge("clear", "Matches payout"))}
    ${metric("book", "Recorded sales", r.sales, salesFlag)}
   </div>
   <div class="banner ${r.status}">${icon(r.status === "review" ? "alert" : r.status === "clear" ? "check" : "info")}
   <div><h3>${esc(r.title)}</h3><p>${esc(r.notes.slice(0, 3).join(" ").slice(0, 470))}${r.notes.length > 3 ? " See all findings below." : ""}</p></div>
   ${!simulation && first ? `<button data-omit="${first.id}" class="secondary">Preview without ${esc(first.id)}</button>` : ""}</div>
   <section class="panel">
    <div class="tabs">${[
      ["trace", "trace", "Order trace"],
      ["ask", "stars", "Ask PayoutLens"],
      ["history", "time", "History"],
    ]
      .map(
        ([id, symbol, name]) =>
          `<button data-tab="${id}" class="${tab === id ? "active" : ""}">${icon(symbol)}${name}</button>`,
      )
      .join("")}</div>
    <div id="content"></div>
   </section>
   <div class="links"><div class="flex"><a href="${base()}/records.json" download>${icon("download")}Original JSON</a>
    ${meta.origin !== "sample" ? `<a href="${base()}/original" download>Source file</a>` : ""}</div>
    <span>${meta.origin === "sample" ? "Synthetic example" : `Saved locally · ${esc(date(meta.created_at))}`} · USD</span></div>`;
    drawTab();
  }
  function drawTab() {
    const { payout: p, result: r, sources } = active();
    if (tab === "ask") {
      $("#content").innerHTML =
        `<div class="padded"><h3>Ask about this payout</h3><p class="muted">${health.chat_configured ? "Optional Ollama drafts with source checks" : "Calculations and source excerpts"} · ${esc(health.vector)} search</p>
      <div class="prompts flex">${["Why is this flagged?", "How is the deposit calculated?", "What should I check next?"].map((t) => `<button data-q="${t}">${t}</button>`).join("")}</div>
      <form class="flex" id="askForm"><input required maxlength="320" id="question" aria-label="Question" placeholder="Ask about sales, fees or missing orders"><button class="primary">Ask</button></form>
      <div id="answer">${sources.map(article).join("")}</div></div>`;
      return;
    }
    if (tab === "history") {
      $("#content").innerHTML =
        `<div class="padded">${current.events.map((e) => `<div class="event"><b>${stateLabels[e.action]}</b> <span class="muted"> · ${date(e.at)}</span><p>${esc(e.note)}</p></div>`).join("")}</div>`;
      return;
    }
    const groups = new Map(p.charges.map((c) => [c.order, { charge: c, docs: [] }]));
    for (const d of p.documents) {
      if (!groups.has(d.order)) groups.set(d.order, { docs: [] });
      groups.get(d.order).docs.push(d);
    }
    const dupes = new Map(r.repeated.map((x) => [x.order, x])),
      partial = new Set(r.partial);
    const rows = [...groups]
      .map(([key, { charge: c, docs }]) => {
        const flag = dupes.get(key);
        const status = !c
          ? badge("unknown", "No order link")
          : flag
            ? badge("review", "Possible duplicate")
            : !docs.length
              ? badge("unknown", "Missing sale")
              : partial.has(key)
                ? badge("unknown", "Check amount")
                : badge("clear", "Matched");
        const entries = docs
          .map(
            (
              d,
            ) => `<div class="doc"><div class="flex"><code>${esc(d.id)}</code><b>${money(d.cents)}</b></div>
      <small>${esc(d.kind)} · ${esc(d.source)} ${d.invoice ? "· " + esc(d.invoice) : ""}</small>
      ${!simulation && flag && d.kind === "Sales receipt" ? `<button class="link" data-omit="${d.id}">Preview without this</button>` : ""}</div>`,
          )
          .join("");
        return `<tr><td><code>${esc(key || "Unknown")}</code></td><td>${c ? `<code>${esc(c.id)}</code><small>${money(c.cents)} · ${money(c.fee_cents)} fee</small>` : "No charge linked"}</td><td>${entries || "No record linked"}</td><td>${status}${flag ? `<small>${money(flag.possible_cents)} possible extra</small>` : ""}</td></tr>`;
      })
      .join("");
    $("#content").innerHTML =
      `<div class="tableWrap"><table><thead><tr><th>Order ID</th><th>Processor charge</th><th>Sales records</th><th>Finding</th></tr></thead><tbody>${rows}</tbody></table></div>
  <div class="panelFoot"><b>Next step</b><p class="next">${esc(r.next_step)}</p></div>`;
  }
  function article(d) {
    return `<div class="article"><a href="${esc(d.url)}" target="_blank" rel="noopener noreferrer">${esc(d.id)} · ${esc(d.source)} · ${esc(d.title)} ${icon("arrow")}</a><p>${esc(d.passage)}</p></div>`;
  }
  listen("#main", "click", async (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.tab) {
      tab = b.dataset.tab;
      render();
      return;
    }
    if (b.dataset.omit) {
      const id = current.payout.payout_id;
      const value = await api(base() + "/preview", "POST", { document_id: b.dataset.omit });
      if (current.payout.payout_id !== id) return;
      simulation = value;
      render();
    }
    if (b.id === "reset") {
      simulation = null;
      render();
    }
    if (b.id === "review") {
      $("#reviewForm").reset();
      $("#reviewForm .error").hidden = true;
      $("#decision").value = current.meta.state === "reviewed" ? "open" : "reviewed";
      $("#reviewDialog").showModal();
    }
    if (b.dataset.q) {
      $("#question").value = b.dataset.q;
      $("#askForm").requestSubmit();
    }
  });
  listen("#main", "submit", async (e) => {
    e.preventDefault();
    if (e.target.id !== "askForm") return;
    const out = $("#answer"),
      btn = e.target.querySelector("button"),
      q = $("#question").value.trim();
    if (!q) {
      out.textContent = "Type a question first.";
      return;
    }
    btn.disabled = true;
    out.textContent = "Checking the records and guidance…";
    try {
      const a = await api(base() + "/ask", "POST", { question: q, omit: simulation?.omitted || null });
      out.innerHTML = `<div class="response"><p>${esc(a.answer || "No matching source. Try asking about invoices, duplicate sales or the bank deposit.")}</p>
      ${a.draft ? `<p><b>Local AI draft</b> ${esc(a.draft.explanation)} [${esc(a.draft.citations.join(", "))}]</p>` : ""}
      <p class="muted">${esc(a.retrieval)} · ${esc(a.generation)}</p></div>${a.sources.map(article).join("")}`;
    } catch (err) {
      out.textContent = err.message;
    } finally {
      btn.disabled = false;
    }
  });
  listen("#reviewForm", "submit", async (e) => {
    e.preventDefault();
    const f = e.target,
      b = f.querySelector("[type=submit]");
    b.disabled = true;
    try {
      current = await api(base() + "/review", "PATCH", {
        state: $("#decision").value,
        note: $("#note").value.trim(),
        revision: current.meta.revision,
      });
      $("#reviewDialog").close();
      tab = "history";
      render();
      await refreshList();
      notify("Review saved.");
      await updateStorage();
      window.dispatchEvent(new Event("payout-changed"));
    } catch (err) {
      showError(f, err);
    } finally {
      b.disabled = false;
    }
  });
  $$("[data-close]").forEach((b) => b.addEventListener("click", () => b.closest("dialog").close()));

  function input(label, field, value = "", optional = false, decimal = false) {
    return `<label>${label}<input data-field="${field}" value="${esc(value)}" ${optional ? "" : "required"} ${decimal ? 'inputmode="decimal" placeholder="0.00"' : ""}></label>`;
  }
  const removeButton = (name) =>
    `<button class="remove" type="button" aria-label="Remove ${name}">${icon("close")}</button>`;
  function addCharge(id = "", order = "", amount = "", fee = "") {
    $("#charges").insertAdjacentHTML(
      "beforeend",
      `<div class="charge">${input("Charge ID", "id", id)}${input("Order ID", "order", order)}${input("Amount ($)", "amount", amount, false, true)}${input("Fee ($)", "fee", fee, false, true)}${removeButton("charge")}</div>`,
    );
  }
  function addDoc(id = "", order = "", source = "", amount = "") {
    $("#documents").insertAdjacentHTML(
      "beforeend",
      `<div class="document">
 <label>Type<select data-field="kind"><option>Sales receipt</option><option>Invoice</option><option>Payment</option></select></label>
 ${input("Record ID", "id", id)}${input("Order ID", "order", order, true)}${input("Source", "source", source)}${input("Amount ($)", "amount", amount, false, true)}${removeButton("record")}
 <label class="invoiceLink" hidden>Linked invoice ID<input data-field="invoice" disabled></label></div>`,
    );
  }
  function swapMode(m) {
    mode = m;
    $$("#modes button").forEach((b) => b.classList.toggle("active", b.dataset.mode === m));
    for (const id of ["baseFields", "manual", "file", "sandbox"]) {
      const sec = $("#" + id);
      sec.hidden = id === "baseFields" ? m === "file" : id !== m;
      sec
        .querySelectorAll("input,select,textarea")
        .forEach((n) => (n.disabled = sec.hidden || !!n.closest(".invoiceLink[hidden]")));
    }
    $("#entry .error").hidden = true;
    $("#refs").required = m === "sandbox";
    $("#uploadFile").required = m === "file";
    $("#saveEntry").textContent = m === "manual" ? "Analyze & save" : "Import & analyze";
    $("#sandboxStatus").textContent = health.sandbox_configured
      ? "Test credentials configured. No external records will be changed."
      : "Set STRIPE_TEST_KEY, QBO_REALM_ID and QBO_SANDBOX_TOKEN on the server first. Manual entry and file import work without credentials.";
    $("#saveEntry").disabled = m === "sandbox" && !health.sandbox_configured;
  }
  listen("#create", "click", () => {
    $("#entry").reset();
    $("#charges").innerHTML = "";
    $("#documents").innerHTML = "";
    addCharge();
    addDoc();
    swapMode("manual");
    $("#newDialog").showModal();
    $("#newDialog").scrollTop = 0;
  });
  listen("#modes", "click", (e) => {
    if (e.target.dataset.mode) swapMode(e.target.dataset.mode);
  });
  listen("#manual", "click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.classList.contains("remove")) {
      b.parentElement.remove();
      return;
    }
    if (b.id === "addCharge") addCharge();
    if (b.id === "addDoc") addDoc();
    if (b.id === "fill") {
      $("#name").value = "Weekend counter sales";
      $("#payoutID").value = "po_" + Date.now();
      $("#bank").value = "145.50";
      $("#charges").innerHTML = "";
      $("#documents").innerHTML = "";
      addCharge("ch_901", "ORD-901", "150.00", "4.50");
      addDoc("SR-101", "ORD-901", "Point of sale", "150.00");
      addDoc("SR-102", "ORD-901", "Stripe import", "150.00");
    }
  });
  listen("#documents", "change", (e) => {
    if (e.target.dataset.field !== "kind") return;
    const group = e.target.closest(".document").querySelector(".invoiceLink"),
      needed = e.target.value === "Payment";
    group.hidden = !needed;
    group.querySelector("input").disabled = !needed;
    group.querySelector("input").required = needed;
  });
  function cents(value) {
    if (!/^\d{1,10}(\.\d{1,2})?$/.test(value.trim()))
      throw Error("Enter dollars and up to two decimal places, without commas or currency symbols.");
    const [n, d = ""] = value.trim().split(".");
    return Number(n) * 100 + Number(d.padEnd(2, "0"));
  }
  function fields(node) {
    return Object.fromEntries(
      [...node.querySelectorAll("[data-field]:enabled")].map((x) => [x.dataset.field, x.value.trim()]),
    );
  }
  function entryData() {
    const data = {
      name: $("#name").value.trim(),
      payout_id: $("#payoutID").value.trim(),
      bank_cents: cents($("#bank").value),
    };
    if (mode === "sandbox") {
      data.qbo_documents = $("#refs")
        .value.trim()
        .split(/\n+/)
        .map((line) => {
          const m = /^(SalesReceipt|Invoice):(\d+)$/.exec(line.trim());
          if (!m) throw Error("Use one SalesReceipt:ID or Invoice:ID per line.");
          return { kind: m[1], id: m[2] };
        });
      return data;
    }
    data.currency = "USD";
    data.charges = $$(".charge")
      .map(fields)
      .map((x) => ({ id: x.id, order: x.order, cents: cents(x.amount), fee_cents: cents(x.fee) }));
    data.documents = $$(".document")
      .map(fields)
      .map((x) => ({
        id: x.id,
        order: x.order || null,
        kind: x.kind,
        source: x.source,
        cents: cents(x.amount),
        invoice: x.invoice || null,
      }));
    if (!data.charges.length) throw Error("Add at least one processor charge.");
    return data;
  }
  listen("#entry", "submit", async (e) => {
    e.preventDefault();
    const btn = $("#saveEntry");
    btn.disabled = true;
    try {
      let result;
      if (mode === "file") {
        const fd = new FormData();
        fd.append("file", $("#uploadFile").files[0]);
        result = await api("/api/import", "POST", fd);
      } else
        result = await api(mode === "sandbox" ? "/api/sandbox" : "/api/payouts", "POST", entryData());
      $("#newDialog").close();
      $("#filter").value = "";
      $("#search").value = "";
      await refreshList();
      await choose(result.payout.payout_id, result);
      notify(result.created ? "Payout saved and analyzed." : "This payout was already saved.");
      await updateStorage();
      window.dispatchEvent(new Event("payout-changed"));
    } catch (err) {
      showError(e.target, err);
    } finally {
      btn.disabled = mode === "sandbox" && !health.sandbox_configured;
    }
  });
  async function updateStorage() {
    storage = await api("/api/storage");
    $("#storageText").textContent = !storage.configured
      ? "Local storage"
      : storage.failed
        ? "S3 retry"
        : storage.pending
          ? "S3 pending"
          : !storage.eligible
            ? "S3 configured"
            : "S3 synced";
    $("#syncBtn").hidden = !storage.configured;
    $("#cloudInfo").innerHTML =
      `<h3>${storage.configured ? "Amazon S3 backups" : "Local SQLite storage"}</h3>
 <p>${storage.eligible} saved payout${storage.eligible === 1 ? "" : "s"} on this computer. The six examples stay local.</p>` +
      (storage.configured
        ? `<p>${storage.synced} backed up · ${storage.pending} pending · ${storage.failed} waiting for retry</p>
 <p>${storage.last_sync ? "Last successful upload on " + date(storage.last_sync) + "." : "The worker checks for new uploads every 12 seconds."}</p>
 ${storage.error ? `<p class="error">${esc(storage.error)}. Check your AWS configuration. Records are saved locally and the worker will retry.</p>` : ""}
 <p>Each private payout archive includes the original file, case data, report and review history. See the recovery instructions in the project guide.</p><p>Invoices and expenses have a separate private backup option. See Business settings.</p>`
        : `<p>Amazon S3 is off. No files are being sent to AWS.</p><p>To enable private backups, configure the bucket and AWS profile in the launcher environment. See <code>infra/README.md</code> for setup and restore instructions.</p>`);
  }
  listen("#cloudButton", "click", async () => {
    await updateStorage();
    $("#storageDialog").showModal();
  });
  listen("#syncBtn", "click", async () => {
    const b = $("#syncBtn");
    b.disabled = true;
    b.textContent = "Syncing…";
    try {
      await api("/api/storage/sync", "POST");
      await updateStorage();
    } finally {
      b.disabled = false;
      b.textContent = "Sync now";
    }
  });
  async function init() {
    await window.accessReady;
    [health] = await Promise.all([api("/api/health"), updateStorage(), refreshList()]);
    if (!account.temporary) {
      setInterval(() => {
        if (!document.hidden)
          updateStorage().catch(() => ($("#storageText").textContent = "Disconnected"));
      }, 15000);
    }
  }
  const ready = init().catch(
    (err) =>
      ($("#main").innerHTML =
        `<div class="error">${esc(err.message)}. Check that the Python server is running and reload the page.</div>`),
  );

  window.PL = {
    api,
    notify,
    esc,
    money,
    cents,
    ready,
    async show(id) {
      await ready;
      await refreshList();
      $("#filter").value = "";
      $("#search").value = "";
      drawQueue();
      await choose(
        items.find((i) => i.payout_id === id)?.payout_id ||
          current?.payout.payout_id ||
          items[0].payout_id,
      );
    },
    getItems: () => items,
    getHealth: () => health,
  };
})();
