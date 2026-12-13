"use strict";
// Page controls use the same modal, API client and book selector as the rest of the app.
window.buildWorkflows = ({
  root,
  getData,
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
  changed,
  detail,
}) => {
  const { api, esc: e, money, cents } = window.PL,
    I = window.drawSymbol,
    $ = (s) => document.querySelector(s);
  let report,
    reviewable = [],
    tab = "open",
    limit = 40,
    term = "",
    urlKey = "",
    feed = [];
  const canEdit = () => account.role !== "viewer";
  const category = (key = "Operations") =>
    `<label>Category<select name="category">${["Operations", "Software", "Supplies", "Travel", "Marketing", "Payroll", "Other"].map((v) => option(v, v, key)).join("")}</select></label>`;
  const net = (n) => (n > 0 ? "+" : "") + money(n);
  const bankUrl = () => root() + "/bank";
  const bankRow = (id) => report.rows.find((row) => row.bank_id === id);
  const tag = (status) =>
    `<span class="matchTag ${status}">${I({ matched: "check-check", suggested: "link-2", missing: "circle-alert", review: "scan-search" }[status])}${{ matched: "Matched", suggested: "Suggested", missing: "No match", review: "Check manually" }[status]}</span>`;
  const exportLink = () =>
    `<a class="secondary" href="${bankUrl()}/report.csv" download>${I("download")}Report</a>`;
  const uploadButton = () =>
    canEdit() && !account.temporary ? action("bankUpload", I("upload") + "Import CSV", "secondary") : "";
  async function bankPage() {
    const url = bankUrl();
    if (url !== urlKey) {
      tab = "open";
      term = "";
      limit = 40;
      urlKey = url;
    }
    stage.innerHTML = '<p class="muted" id="checkingBank">Checking statement lines…</p>';
    const target = $("#checkingBank");
    let data;
    try {
      data = await api(url);
    } catch (err) {
      if (target.isConnected) target.textContent = "Could not load the statement. " + err.message;
      return;
    }
    if (!target.isConnected || url !== bankUrl()) return;
    report = data;
    const rows = report.rows,
      n = rows.length,
      m = report.matched;
    const demo = getData().profile.book === "demo";
    if (!n) {
      stage.innerHTML =
        title("Bank matching", "Compare statement lines with the payments in your books.") +
        `<section class="box bankIntro"><div>
    <span class="disc sky">${I("landmark")}</span><h2>Does every bank line have a record?</h2>
    <p>Match deposits and debits by net amount, posting date and reference. You review every link before it is saved.</p>
    <div class="flex wrap">${!canEdit() ? "A bookkeeper can load the first statement." : (demo ? action("bankExample", I("files") + "Use example statement", "primary") : "") + uploadButton()}</div>
    <small>${demo ? "Practice with five entries, including a missing fee." : "One USD bank account per company book."}</small></div>
    <div class="bankIllustration"><span class="eyebrow">EXAMPLE DEPOSIT</span><div class="linePair">Customer receipt <b>$100.00</b></div><div class="linePair">Processor fee <b>−$3.00</b></div><div class="linePair">Bank deposit <b>$97.00</b></div><p>${I("circle-check")} One net match · no new sale</p></div></section>`;
      return;
    }
    const count = new Map();
    for (const r of rows)
      for (const c of r.candidates) count.set(c.token, 1 + (count.get(c.token) || 0));
    reviewable = rows
      .filter(
        (r) =>
          r.status === "suggested" &&
          r.candidates[0].basis === "Reference" &&
          count.get(r.candidates[0].token) === 1,
      )
      .slice(0, 100);
    const percent = Math.round((m / n) * 100);
    if (m === n && tab === "open") tab = "all";
    stage.innerHTML =
      title(
        "Bank matching",
        `${demo ? "Practice statement" : "USD statement"} · ${date(data.start, true)} – ${date(data.end, true)}`,
        exportLink() + uploadButton(),
      ) +
      `<div class="box bankPulse">
 <div class="bankScore"><svg viewBox="0 0 72 72" role="img" aria-label="${percent}% of lines matched"><circle cx="36" cy="36" r="30"/><circle cx="36" cy="36" r="30" pathLength="100" stroke-dasharray="${percent} 100" transform="rotate(-90 36 36)"/><text x="36" y="41" text-anchor="middle">${percent}%</text></svg>
 <div><small>Matched lines</small><strong>${m} of ${n}</strong></div></div>
 <div><small>Net statement activity</small><strong>${net(data.total)}</strong></div>
 <div><small>Matched net activity</small><strong>${net(data.cleared)}</strong></div>
 <div><small>Unmatched · absolute total</small><strong class="${m < n ? "amberInk" : "greenInk"}">${money(data.outstanding)}</strong></div>
 </div>
 <section class="box bankPanel">
 <div class="rowBetween wrap"><h2>Statement lines</h2>${reviewable.length && canEdit() ? action("bankBatch", I("check-check") + "Review " + reviewable.length + " exact " + (reviewable.length === 1 ? "match" : "matches"), "primary") : ""}</div>
 <div class="rowBetween wrap bankTools"><div class="chips" id="bankTabs"></div><label class="localSearch">${I("search")}<input id="bankQuery" maxlength="90" value="${e(term)}" placeholder="Search bank lines" aria-label="Search bank lines"></label></div>
 <div id="bankRows"></div></section>
 <section class="box bankExtra"><details><summary>Unlinked payments in the same date range (${data.ledger_only.length})</summary><p class="muted">Match an existing payment only once. The bank posting date may differ by up to three days. Activity outside this statement can remain unlinked.</p>
 ${
   data.ledger_only
     .slice(0, 150)
     .map((p) =>
       choice(
         "detail",
         "receipt",
         p.party + " · " + net(p.net),
         date(p.paid_on, true) + " · " + p.record,
         p.record,
       ),
     )
     .join("") || empty("No unlinked payments", "For the current statement period.")
 }${data.ledger_only.length > 150 ? '<p class="muted">Showing the most recent 150. See Transactions for the full history.</p>' : ""}</details></section>`;
    $("#bankQuery").oninput = (ev) => {
      term = ev.target.value;
      limit = 40;
      drawRows();
    };
    drawRows();
  }
  function drawRows() {
    const rows = report.rows;
    $("#bankTabs").innerHTML = Object.entries({ open: "To review", matched: "Matched", all: "All" })
      .map(([k, v]) =>
        action(
          "bankTab",
          v +
            " · " +
            (k === "all"
              ? rows.length
              : k === "matched"
                ? report.matched
                : rows.length - report.matched),
          tab === k ? "on" : "",
          k,
          `aria-pressed="${k === tab}"`,
        ),
      )
      .join("");
    const filtered = rows.filter(
      (r) =>
        (tab === "all" || (tab === "matched") === !!r.linked) &&
        [r.description, r.bank_id, r.linked?.record, ...r.candidates.map((p) => p.record)]
          .join(" ")
          .toLowerCase()
          .includes(term.toLowerCase().trim()),
    );
    $("#bankRows").innerHTML =
      filtered
        .slice(0, limit)
        .map((r) => {
          const p = r.linked || r.candidates[0];
          return action(
            "bankLine",
            `<span class="bankParty"><span class="disc ${r.amount > 0 ? "mint" : "sky"}">${I(r.amount > 0 ? "arrow-down-left" : "arrow-up-right")}</span><span><b>${e(r.description)}</b><small>${date(r.posted)} · ${e(r.bank_id)}</small></span></span>
   <span class="bankEvidence">${r.linked ? "Linked to " + e(p.record) : r.candidates.length > 1 ? r.candidates.length + " possible payments" : p ? e(p.record) : "No payment found"}<small>${r.linked ? "By " + e(r.linked_by) : p ? e(p.basis) + " · " + (p.difference ? p.difference + "d apart" : "same day") : "Check the original statement"}</small></span>
   ${tag(r.status)}<strong class="${r.amount > 0 ? "greenInk" : ""}">${net(r.amount)}</strong>${I("chevron-right")}`,
            "rowHit bankRow",
            r.bank_id,
          );
        })
        .join("") ||
      empty(
        term ? "No matches for that search" : tab === "matched" ? "No links yet" : "All lines reviewed",
        term
          ? "Try a different name or ID."
          : tab === "matched"
            ? "Review a suggested match to begin."
            : "Review the unlinked payments below as a final check.",
      );
    if (filtered.length > limit)
      $("#bankRows").insertAdjacentHTML("beforeend", action("bankMore", "Show more", "moreBtn"));
  }
  function bankDialog(id) {
    const r = bankRow(id);
    let html = `<div class="notice"><b>${e(r.description)} · ${net(r.amount)}</b><p>${e(r.bank_id)} · posted ${date(r.posted, true)}</p></div>`;
    if (r.linked) {
      const p = r.linked;
      html += choice(
        "detail",
        "receipt",
        p.party + " · " + p.record,
        money(p.amount) +
          (p.fee ? " less " + money(p.fee) + " in fees" : "") +
          " · " +
          date(p.paid_on, true),
        p.record,
      );
      html += `<p class="muted">Matched by ${e(r.linked_by)} · ${e(new Date(r.linked_at).toLocaleString())}. Unlinking leaves the original payment in place.</p>`;
      if (canEdit())
        html += `<form id="unlinkForm" data-id="${id}">${formBottom("Unlink payment")}</form>`;
    } else if (r.candidates.length) {
      html += `<h3>Choose a payment</h3><p class="muted">The net amount matches and the dates are within three days. Check the reference before confirming. Linking leaves cash unchanged.</p><form id="matchForm" data-id="${id}">${r.candidates.map((c) => `<label class="matchChoice"><input type="radio" name="token" required value="${e(c.token)}" ${r.status === "suggested" ? "checked" : ""}><span><b>${e(c.party)} · ${e(c.record)}</b><small>${date(c.paid_on, true)} · ${e(c.basis)} · ${net(c.net)} net${c.fee ? " after " + money(c.fee) + " fee" : ""}</small><small>Payment ${e(c.token)}</small></span></label>`).join("")}${canEdit() ? formBottom("Confirm match") : ""}</form>`;
    } else {
      html += `<h3>No eligible payment</h3><p class="muted">No unlinked payment has this net amount within three days. Check the date and fees. If a payment already exists, leave the line for review.</p>`;
      if (canEdit() && r.amount < 0)
        html += `<form id="feeForm" data-id="${id}" data-record="FEE-${crypto.randomUUID().slice(0, 8).toUpperCase()}"><h3>Record a missing expense</h3>${field("Vendor", "party", r.description.slice(0, 85), 'maxlength="85" required')}${category()}<label class="checkline"><input type="checkbox" name="approved" required>I verified this debit is missing. Reduce cash by ${money(-r.amount)} and link the new expense.</label>${formBottom("Record and match")}</form>`;
      else html += action("go", "Check transactions", "secondary", "transactions");
    }
    showPanel(r.linked ? "Matched payment" : "Review bank line", html);
  }
  function batch() {
    showPanel(
      "Review exact matches",
      `<p class="muted">Each reference identifies a single eligible payment with the same net amount. Check the suggested links. This adds no new cash activity.</p>
 <form id="matchBatch">${reviewable
   .map((r) => {
     const p = r.candidates[0];
     return `<label class="matchChoice"><input type="checkbox" name="linked" value="${r.bank_id}" checked><span><b>${e(r.description)} · ${net(r.amount)}</b><small>${e(r.bank_id)} · ${date(r.posted)} → ${e(p.record)} · ${date(p.paid_on)} · ${e(p.party)}</small></span></label>`;
   })
   .join("")}${formBottom("Confirm selected links")}</form>`,
    );
  }
  function upload() {
    showPanel(
      "Import bank statement",
      `<p class="muted">One USD account per book. Use a unique bank ID for each posted transaction. Dates use YYYY-MM-DD. Enter deposits as positive dollars and debits as negative dollars.</p><a class="blueLink" href="${bankUrl()}/template.csv" download="bank-template.csv">${I("download")}Download CSV headers</a>
 <form id="bankFile"><label>UTF-8 CSV · up to 500 lines and 512 KiB<input type="file" name="file" required accept=".csv,text/csv"></label><p class="muted">Re-importing identical lines is safe. A conflicting ID cancels the whole import. No payments are posted by importing a statement.</p>${formBottom("Import for review")}</form>`,
    );
  }

  function rules() {
    const { recurring, today, scheduled } = getData();
    const next7 = offset(today, 7),
      next30 = offset(today, 30);
    const soon = scheduled.filter((s) => s.date <= next30),
      total = soon.reduce((sum, s) => sum + s.amount, 0);
    let header = `<div class="notice"><b>${money(total)} scheduled through ${date(next30, true)}</b><p>These commitments appear in Cash planner. Approving creates an unpaid bill and replaces that occurrence in the projection. No money is sent.</p></div><div class="rowBetween wrap"><h3>Active schedules · ${recurring.length}</h3>${canEdit() ? action("newRule", I("plus") + "New schedule", "primary") : ""}</div>`;
    const groups = recurring
      .map(
        (
          r,
        ) => `<article class="ruleCard"><div class="rowBetween"><strong>${e(r.party)}</strong><b>${money(r.amount)}</b></div>
 <small>${e(r.category)} · ${e(r.cadence)} · next due ${date(r.next_due, true)}</small>
 <div class="flex wrap">${r.next_due <= next7 ? `<span class="matchTag missing">${r.next_due < today ? "Overdue" : "Ready for review"}</span>` : ""}
 ${canEdit() ? (r.next_due <= next7 ? action("issueRule", "Review bill", "blueLink", r.id) : "") + action("skipRule", "Skip once", "blueLink", r.id) + action("endRule", "End series", "blueLink", r.id) : ""}</div></article>`,
      )
      .join("");
    showPanel(
      "Recurring bills",
      header +
        (groups || empty("No recurring bills", "Add rent, software or another regular expense.")) +
        (scheduled.length
          ? `<details><summary>Upcoming commitments · 90 days</summary>${scheduled.map((s) => `<div class="linePair"><span>${date(s.date, true)} · ${e(s.party)}</span><b>${money(s.amount)}</b></div>`).join("")}</details>`
          : "") +
        action("go", "Open cash planner " + I("arrow-right"), "blueLink", "planner"),
    );
  }
  function newRule() {
    const day = getData().today;
    showPanel(
      "New recurring bill",
      `<form id="ruleForm" data-id="PLAN-${crypto.randomUUID().slice(0, 10)}">
 ${field("Vendor", "party", "", 'required maxlength="85" placeholder="e.g. Studio rent"')}
 <div class="formGrid">${field("Amount ($)", "amount", "", 'required inputmode="decimal" placeholder="0.00"')}${category()}</div>
 <div class="formGrid"><label>Repeat<select name="cadence"><option value="monthly">Monthly</option><option value="weekly">Weekly</option></select></label>
 ${field("First due date", "anchor", offset(day, 3), `required min="${day}" max="${offset(day, 365)}"`, "date")}</div>
 <p class="muted">A reminder appears seven days before each bill. Monthly schedules return to the original day after shorter months. The schedule changes your forecast. You approve each bill and record payment separately.</p>
 ${formBottom("Save schedule")}</form>`,
    );
  }
  function confirmRule(cmd, id) {
    const r = getData().recurring.find((x) => x.id === id);
    const [label, explain, op] = {
      issueRule: [
        "Create unpaid bill",
        "This updates open bills and preserves the projected expense. Record a payment only when it happens.",
        "issue",
      ],
      skipRule: [
        "Skip this occurrence",
        "Remove this date from the projection and move to the next due date.",
        "skip",
      ],
      endRule: [
        "End this series",
        "Remove all unapproved occurrences from the forecast. Existing bills and payments stay in the ledger.",
        "end",
      ],
    }[cmd];
    showPanel(
      label,
      `<form id="ruleAction" data-action="${op}" data-id="${id}" data-due="${r.next_due}">
 <div class="notice"><b>${e(r.party)} · ${money(r.amount)}</b><p>${e(r.category)} · Due ${date(r.next_due, true)}</p></div><p>${explain}</p>${formBottom(label)}</form>`,
    );
  }
  async function reminders() {
    const url = root();
    const current = await api(url + "/notices");
    if (url !== root()) return;
    feed = current;
    const count = current.filter((n) => n.unread).length;
    $("#reminderCount").hidden = !count;
    $("#reminderCount").textContent = String(count);
    $("#bell").setAttribute(
      "aria-label",
      count ? `Open alerts, ${count} unread bill reminders` : "Open alerts",
    );
  }
  async function openBell(todo) {
    showPanel("Needs attention", `<div id="reminderFeed"></div>${todo()}`);
    const el = $("#reminderFeed");
    await reminders();
    if (!el.isConnected) return;
    el.innerHTML =
      `<div class="rowBetween wrap"><b>Bill reminders</b>${feed.some((n) => n.unread) ? action("seenRules", "Mark as read") : action("rules", "Recurring bills")}</div>` +
      feed
        .map((n) =>
          choice(
            "rules",
            "calendar-clock",
            (n.unread ? "New · " : "") + n.party + " · " + money(n.amount),
            "Due " + date(n.due, true) + " · Review schedule",
          ),
        )
        .join("") +
      "<hr>";
  }
  function rating(ticket) {
    return `<div class="rating" data-ticket="${ticket}"><div class="rowBetween wrap"><b>Was this answer helpful?</b>${action("quality", "Answer quality")}</div><div class="chips">
 ${Object.entries({
   helpful: "Helpful",
   numbers: "Wrong figures",
   sources: "Weak sources",
   unclear: "Unclear",
   irrelevant: "Off topic",
 })
   .map(([k, v]) => action("vote", v, "", k, 'aria-pressed="false"'))
   .join("")}
 </div><small role="status">Only the rating and answer metadata are saved.</small></div>`;
  }
  async function quality() {
    showPanel("Answer quality", '<div id="qualityReport">Checking examples…</div>');
    const target = $("#qualityReport"),
      q = await api(root() + "/quality");
    if (!target.isConnected) return;
    target.innerHTML = `<div class="notice"><b>${q.rated ? (q.feedback.helpful || 0) + " of " + q.rated + " ratings marked helpful" : "No ratings yet"}</b><p>${q.answers} ${q.answers === 1 ? "answer" : "answers"} · ${q.clarifications} clarifications · ${q.with_sources} with sources · ${q.fallbacks} model fallbacks</p></div>
 <p class="muted">Most recent 500 questions in this book. Each answer accepts one editable rating. The feedback log stores no question, answer text or amounts.</p>
 ${Object.entries({
   numbers: "Wrong figures",
   sources: "Weak sources",
   unclear: "Unclear",
   irrelevant: "Off topic",
 })
   .map(([k, l]) => (q.feedback[k] ? `<div class="linePair">${l}<b>${q.feedback[k]}</b></div>` : ""))
   .join("")}
 <h3>Regression checks</h3>
 <p class="muted">Fixed examples for the local parser and source index. These checks are separate from user ratings. They cannot establish accuracy on new customer questions.</p>
 ${Object.entries({
   inputs: "Extracted forecast inputs",
   clarification: "Asked for clarification",
   retrieval: "Expected source ranked first",
 })
   .map(([k, title]) => {
     const a = q.checks.filter((x) => x.group === k),
       n = a.filter((x) => x.passed).length;
     return `<details class="qualityCheck"><summary>${title} · ${n}/${a.length}</summary>
  ${a.map((x) => `<p>${I(x.passed ? "circle-check" : "circle-x")}${e(x.question)}<b>${x.passed ? "Pass" : "Fail"}</b></p>`).join("")}</details>`;
   })
   .join("")}${action("assistant", "Ask another question " + I("arrow-right"), "secondary")}`;
  }
  async function command(cmd, id, btn) {
    switch (cmd) {
      case "bankExample": {
        btn.disabled = true;
        try {
          await api(bankUrl() + "/example", "POST");
          term = "";
          tab = "open";
          await changed("Example loaded. Your cash is unchanged.");
        } finally {
          btn.disabled = false;
        }
        return;
      }
      case "bankLine":
        return bankDialog(id);
      case "bankUpload":
        return upload();
      case "bankBatch":
        return batch();
      case "bankTab":
        tab = id;
        limit = 40;
        return drawRows();
      case "bankMore":
        limit += 40;
        return drawRows();
      case "rules":
        return rules();
      case "newRule":
        return newRule();
      case "issueRule":
      case "endRule":
      case "skipRule":
        return confirmRule(cmd, id);
      case "seenRules":
        await api(root() + "/notices/read", "POST");
        await reminders();
        $("#reminderFeed")
          .querySelectorAll(".task b")
          .forEach((el) => (el.textContent = el.textContent.replace(/^New · /, "")));
        btn.textContent = "Read";
        btn.disabled = true;
        return;
      case "quality":
        return quality();
      case "vote": {
        const area = btn.closest(".rating");
        const buttons = area.querySelectorAll(".chips button");
        buttons.forEach((b) => (b.disabled = true));
        try {
          await api(root() + "/feedback/" + area.dataset.ticket, "PUT", { rating: id });
          buttons.forEach((b) => {
            b.classList.toggle("on", b === btn);
            b.setAttribute("aria-pressed", String(b === btn));
          });
          area.querySelector("small").textContent = "Rating saved. Choose another option to change it.";
        } finally {
          buttons.forEach((b) => (b.disabled = false));
        }
        return;
      }
    }
  }
  async function submit(form, fields) {
    const { id } = form.dataset;
    let msg = "",
      p = bankUrl() + "/" + id;
    let revision = report?.revision;
    switch (form.id) {
      case "bankFile": {
        const file = fields.file;
        if (file.size > 512 * 1024) throw Error("Choose a CSV of at most 512 KiB.");
        const result = await api(bankUrl() + "/import", "POST", new FormData(form));
        term = "";
        tab = "open";
        msg = `${result.added} new · ${result.reused} already imported`;
        break;
      }
      case "matchBatch": {
        const ids = new FormData(form).getAll("linked");
        if (!ids.length) throw Error("Select at least one statement line.");
        const r = await api(bankUrl() + "/confirm", "POST", { revision, ids });
        msg = `${r.confirmed} links confirmed. Cash is unchanged.`;
        break;
      }
      case "matchForm":
        await api(p + "/link", "POST", { revision, token: fields.token });
        msg = "Payment matched. Cash is unchanged.";
        break;
      case "unlinkForm":
        await api(p + "/unlink", "POST", { revision, token: bankRow(id).token });
        tab = "open";
        msg = "Match removed. The payment is unchanged.";
        break;
      case "feeForm":
        await api(p + "/expense", "POST", {
          revision,
          id: form.dataset.record,
          approved: !!fields.approved,
          category: fields.category,
          party: fields.party.trim(),
        });
        msg = "Paid expense recorded and matched.";
        break;
      case "ruleForm":
        await api(root() + "/recurring", "POST", {
          ...fields,
          party: fields.party.trim(),
          id,
          amount: cents(fields.amount),
        });
        await changed("Schedule saved. Forecast updated.");
        return rules();
      case "ruleAction": {
        const r = await api(root() + "/recurring/" + id, "POST", {
          revision: getData().profile.revision,
          action: form.dataset.action,
          due: form.dataset.due,
        });
        await changed(r.record ? "Unpaid bill created." : "Recurring schedule updated.");
        if (r.record) return detail(r.record);
        return rules();
      }
      default:
        return;
    }
    await changed(msg);
  }
  return { command, submit, bankPage, openBell, reminders, rating, rules };
};
