(() => {
  "use strict";
  const $ = (selector) => document.querySelector(selector);
  const icon = window.drawSymbol;
  const state = $("#gate");
  async function call(endpoint, method = "GET", body) {
    const res = await PLTraffic.request("/api/access/" + endpoint, {
      method,
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
    const v = await res.json().catch(() => ({}));
    if (!res.ok) throw Error(v.detail || "Unable to open your workspace.");
    return v;
  }
  function form(setup) {
    state.innerHTML =
      '<div class="gateFrame"><div class="gateLeft"><div class="wordmark"><img width="32" height="32" alt="" src="/assets/mark.svg">PayoutLens</div><div class="intro"><span class="eyebrow">CASH PLANNING</span><h1>Will cash cover<br>the next payroll?</h1><p>Trace the forecast to each invoice and bill. Try an early collection before you change the books.</p></div>' +
      '<div class="gatePlot"><div class="rowBetween"><span>Projected low</span><small>Sample · USD</small></div><strong>$18,082.50</strong><svg viewBox="0 0 360 112" role="img" aria-label="Illustration of the sample cash balance"><path d="M3 93H358" stroke="#94b3da" stroke-dasharray="5 5"/><path d="M4 14L27 22H64L97 38H124L154 90H219L243 62L271 59L292 19H356" stroke="#60ecc8" stroke-width="3"/><circle cx="154" cy="90" r="5" fill="#60ecc8" stroke="none"/></svg><small>After a $2,000 early receipt</small></div></div>' +
      '<div class="gateForm"><span class="disc sky">' +
      icon("shield-check") +
      "</span><h1>" +
      (setup ? "Set up PayoutLens" : "Welcome back") +
      "</h1><p>" +
      (setup
        ? "Create the owner account on this computer. The demo and your business will have separate records."
        : "Sign in to open your workspace.") +
      '</p><form id="accessForm"><label>Username<input required autofocus autocomplete="username" minlength="3" maxlength="40" name="username" placeholder="Choose a sign-in name"></label><label>Password<input required type="password" autocomplete="' +
      (setup ? "new-password" : "current-password") +
      '" minlength="12" maxlength="128" name="password" placeholder="At least 12 characters"></label>' +
      (setup
        ? '<label>Confirm password<input type="password" autocomplete="new-password" required name="confirm"></label>'
        : "") +
      '<p class="error" role="alert" hidden></p><button class="primary">' +
      (setup ? "Create owner account" : "Sign in") +
      icon("arrow-right") +
      "</button></form><small>Local workspace · Your password stays on this computer.</small></div></div>";
    $("#accessForm").onsubmit = async (ev) => {
      ev.preventDefault();
      const f = ev.target,
        submit = f.querySelector("button"),
        err = f.querySelector(".error");
      err.hidden = true;
      submit.disabled = true;
      try {
        const { username, password, confirm } = Object.fromEntries(new FormData(f));
        if (setup && confirm !== password) throw Error("Passwords must match.");
        await call(setup ? "setup" : "login", "POST", { username, password });
        location.replace("/");
      } catch (error) {
        err.textContent = error.message;
        err.hidden = false;
        submit.disabled = false;
      }
    };
    $("#accessForm input").focus();
  }
  window.accessReady = (async () => {
    let s = await call("session");
    if (!s.authenticated && s.temporary) {
      await call("demo", "POST");
      s = await call("session");
      if (!s.authenticated) throw Error("Allow cookies for this demo, then reload the page.");
    }
    if (!s.authenticated) {
      form(s.setup);
      return new Promise(() => {});
    }
    window.account = s;
    document.body.dataset.role = s.role;
    $("#profileName").textContent = s.temporary ? "Interview demo" : s.username;
    $("#roleText").textContent = s.temporary ? "Temporary · sample data" : s.title + " · " + s.role;
    state.hidden = true;
    document.body.classList.remove("locked");
    document.querySelector(".area").removeAttribute("inert");
    $("#rail").removeAttribute("inert");
    return s;
  })().catch((error) => {
    state.innerHTML = '<section class="gateRecover"><h1>Workspace unavailable</h1><p role="alert"></p><button class="primary" type="button">Try again</button></section>';
    state.querySelector("p").textContent = error.message;
    state.querySelector("button").onclick = () => location.reload();
    return new Promise(() => {});
  });
})();
