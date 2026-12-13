"""Optional end-to-end check in a temporary practice database, with cloud services off."""

import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent


@contextmanager
def service(path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    env = {
        **os.environ,
        "PAYOUT_DB": str(path),
        "PAYOUT_PORT": str(port),
        "PAYOUT_TOOL_MODEL": "",
        "PAYOUT_PUBLIC_HOST": "",
        "RENDER_EXTERNAL_HOSTNAME": "",
        "RENDER": "",
        "PAYOUT_S3_BUCKET": "",
        "PAYOUT_S3_PREFIX": "practice",
        "PAYOUT_CHAT_MODEL": "",
        "PAYOUT_EMBED_MODEL": "",
        "STRIPE_TEST_KEY": "",
        "QBO_SANDBOX_TOKEN": "",
        "QBO_REALM_ID": "",
    }
    proc = subprocess.Popen([sys.executable, "app.py"], cwd=ROOT, env=env)
    try:
        local = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for _ in range(200):
            if proc.poll() is not None:
                raise RuntimeError("Local app stopped before startup")
            try:
                with local.open(url + "/api/health", timeout=1):
                    break
            except OSError:
                time.sleep(0.25)
        else:
            raise RuntimeError("App did not start")
        yield url
    finally:
        proc.terminate()
        proc.wait(timeout=15)


def verify(browser, url):
    page = browser.new_page(viewport={"width": 1390, "height": 900})
    page.set_default_timeout(10000)
    failures = []
    page.on("pageerror", lambda e: failures.append(str(e)))

    def see(sel, content):
        page.locator(sel).filter(has_text=content).first.wait_for()

    def click(sel):
        page.locator(sel).first.click()

    def close():
        click("#sheet [data-cmd=close]")

    def go(path):
        click(f'#destinations a[href="#{path}"]')

    attempts = []

    def busy(route):
        attempts.append(route.request.method)
        route.fulfill(status=503, headers={"Retry-After": "1"}, json={"detail": "Busy"})

    if os.environ.get("PAYOUT_DEMO_ONLY") == "1":
        page.route("**/api/access/demo", busy)
        page.goto(url)
        see(".gateRecover", "Workspace unavailable")
        assert attempts == ["POST"], attempts
        page.unroute("**/api/access/demo")
        attempts.clear()
        page.route("**/api/health", busy)
        click(".gateRecover button")
        see("#stage", "Unable to load the workspace")
        assert attempts == ["GET", "GET"], attempts
        page.unroute("**/api/health")
        attempts.clear()
        click("#stage button")
    else:
        page.goto(url)
        page.fill("#accessForm [name=username]", "demo_owner")
        page.fill("#accessForm [name=password]", "local-test-only-04")
        page.fill("#accessForm [name=confirm]", "local-test-only-04")
        click("#accessForm button")
    see(".stats", "$28,462.50")
    # Simulate a busy server. Read requests may retry once, payment submissions never do.
    def one_failure(route):
        if attempts:
            attempts.append(route.request.method)
            route.continue_()
        else:
            busy(route)

    page.route("**/api/health", one_failure)
    click("#performanceButton")
    see("#perfResults", "Time to response headers")
    click("#perfPing")
    see("#perfMessage", "API 5.")
    assert attempts == ["GET", "GET"], attempts
    page.unroute("**/api/health")
    click(".perfRow summary")
    see(".perfRow[open] div", "Request ID")
    assert "/api/" not in page.locator("#perfResults").inner_text()
    page.set_viewport_size({"width": 320, "height": 780})
    assert page.locator("#sheet").evaluate("s => s.scrollWidth <= s.clientWidth + 1")
    page.set_viewport_size({"width": 1390, "height": 900})
    close()
    attempts.clear()
    page.route("**/api/books/demo/records/test/payments", busy)
    status = page.evaluate("""async () => (await PLTraffic.request(
        "/api/books/demo/records/test/payments", {method: "POST", body: "{}"}
    )).status""")
    assert status == 503 and attempts == ["POST"], (status, attempts)
    page.unroute("**/api/books/demo/records/test/payments")
    click('[data-id="bar"]')
    page.locator("#flow").click(position={"x": 200, "y": 100})
    see("#sheet", "movements")
    close()
    click(".assistant")
    click("#questions button:nth-child(2)")
    see("#reply", "16,082.50")
    click("#reply a")
    see("#warning", "1,917.50 below")
    click("[data-cmd=recover]")
    see("#cashChoices", "1,917.50 today")
    click("#tryForm [data-id='200000']")
    see("#cashChoices", "82.50 above")
    close()
    click("#warning button")
    see("#sheet", "Forma Labs")
    see("#sheet", "7,950")
    close()
    page.locator("#delay").fill("0")
    see("#warning", "532.50 above")
    page.locator("#delay").fill("7")
    see("#warning", "1,917.50 below")
    go("invoices")
    click("[data-cmd=risk]")
    click("#evaluation summary")
    see("#evaluation", "Brier")
    close()
    click("#stage button[data-id=overdue]")
    page.wait_for_url("**/#invoices?filter=overdue")
    page.locator(".chips .on").filter(has_text="Overdue").wait_for()
    with page.expect_download() as report:
        click("#stage a[download]")
    rows = report.value.path().read_text("utf-8-sig").splitlines()
    assert len(rows) == 5 and all("overdue" in text for text in rows[1:]), rows
    click('[data-id="INV-8280"]')
    click("[data-cmd=reminder]")
    assert "3,850" in page.locator("#reminder").input_value()
    click("#sheet [data-cmd=detail]")
    click("[data-cmd=settle]")
    page.fill("#settleForm [name=amount]", "2000")
    click("#settleForm [type=submit]")
    page.locator("#sheet").wait_for(state="hidden")
    see("#listRows", "1,850.00")
    go("planner")
    see("#warning", "82.50 above")
    go("expenses")
    click("button[data-id=unusual]")
    see(".filterText", "above the usual")
    click('[data-id="EXP-3460"]')
    see("#sheet", "median absolute")
    close()
    click("#stage [data-cmd=scan]")
    click("#sheet [data-cmd=exampleScan]")
    page.wait_for_selector("#scanForm")
    assert page.input_value("#scanForm [name=amount]") == "42.50"
    page.check("#scanForm [name=checked]")
    click("#scanForm [type=submit]")
    see("#sheet", "View saved receipt")
    close()
    click("#find")
    page.fill("#quick", "HARBOR OFFICE")
    click("#matches button")
    click("#sheet [data-cmd=reverse]")
    page.fill("#undoForm [name=reason]", "Practice correction")
    click("#undoForm [type=submit]")
    see("#sheet", "Practice correction")
    close()
    go("payouts")
    click("[data-pid=po_604]")
    click("[data-omit='SR-82']")
    see("#main", "Restore original")
    click("#reset")
    go("overview")
    page.reload()
    see(".stats", "$30,462.50")
    # Rate a real answer. Feedback must not change the ledger revision.
    click(".assistant")
    click("#questions button:nth-child(2)")
    click("#reply [data-cmd=vote]")
    see("#reply", "Rating saved")
    click("#reply [data-cmd=quality]")
    see("#qualityReport", "11/11")
    close()
    go("bank")
    click("[data-cmd=bankExample]")
    see(".bankPulse", "0 of 5")
    assert page.locator("[data-cmd=bankUpload]").count() == int(
        os.environ.get("PAYOUT_DEMO_ONLY") != "1"
    )
    click("[data-cmd=bankBatch]")
    click("#matchBatch [type=submit]")
    see(".bankPulse", "4 of 5")
    click(".bankRow[data-id='ST-005']")
    page.check("#feeForm [name=approved]")
    click("#feeForm [type=submit]")
    see(".bankPulse", "5 of 5")
    with page.expect_download() as report:
        click("#stage a[download]")
    rows = report.value.path().read_text("utf-8-sig").splitlines()
    assert len(rows) == 6 and all("matched" in r for r in rows[1:])
    go("expenses")
    click("#stage [data-cmd=rules]")
    click("#sheet [data-cmd=newRule]")
    page.fill("#ruleForm [name=party]", "Studio Broadband")
    page.fill("#ruleForm [name=amount]", "89.50")
    click("#ruleForm [type=submit]")
    see(".ruleCard", "Studio Broadband")
    close()
    click("#bell")
    see("#reminderFeed", "Studio Broadband")
    click("[data-cmd=seenRules]")
    see("#reminderFeed", "Read")
    click("#reminderFeed .task")
    click("[data-cmd=issueRule]")
    click("#ruleAction [type=submit]")
    see("#sheet", "Studio Broadband")
    close()
    go("overview")
    see(".stats", "$30,450.00")
    # A different key for an equal partial payment needs deliberate confirmation.
    for repeat in (False, True):
        click("#find")
        page.fill("#quick", "INV-8280")
        click("#matches button")
        click("#sheet [data-cmd=settle]")
        page.fill("#settleForm [name=amount]", "100")
        click("#settleForm [type=submit]")
        if repeat:
            see("#sheet .error", "Possible duplicate payment")
            page.check("#samePayment input")
            click("#settleForm [type=submit]")
        page.locator("#sheet").wait_for(state="hidden")
        see(".stats", "$30,650.00" if repeat else "$30,550.00")
    for route in ("overview", "transactions", "invoices", "expenses", "planner", "bank", "payouts"):
        page.goto(url + "/#" + route)
        page.locator(f'#destinations a[href="#{route}"][aria-current=page]').wait_for(
            state="attached"
        )
        if route == "bank":
            page.locator(".bankRow").first.wait_for()
        if route == "planner":
            page.locator("#calendar .scheduleRow").first.wait_for()
        for width in (1440, 1024, 768, 390, 320):
            page.set_viewport_size({"width": width, "height": 900})
            page.evaluate(
                "new Promise(resolve => requestAnimationFrame(()=>requestAnimationFrame(resolve)))"
            )
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"), (route, width)
    click(".hamburger")
    go("invoices")
    page.locator(".triple").wait_for()
    assert not failures, failures
    page.close()
    print(
        "Browser workflows, persisted balances, bank review, feedback, recurring bills, duplicate alerts and seven responsive screens passed."
    )


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as folder,
        sync_playwright() as pw,
        service(Path(folder) / "test.db") as url,
    ):
        browser = pw.chromium.launch(executable_path=os.environ.get("PAYOUT_BROWSER") or None)
        try:
            verify(browser, url)
        finally:
            browser.close()
