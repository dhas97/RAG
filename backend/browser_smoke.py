"""Optional browser regression against disposable loopback data. Run from backend."""

import os, secrets, sys, subprocess
from pathlib import Path
from contextlib import ExitStack


def check(url, password):
    from playwright.sync_api import sync_playwright, expect

    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            channel=os.getenv("BROWSER_CHANNEL", "chrome"), headless=True
        )
        page = browser.new_page()
        page.on("pageerror", lambda error: print("BROWSER ERROR", error, flush=True))
        page.set_default_timeout(10000)
        page.set_content("<p>Orchid registration closes Friday.</p>")
        pdf = page.pdf()
        for width in (1280, 375):
            page.set_viewport_size({"width": width, "height": 800})
            page.goto(url)
            page.get_by_label("Username").fill("reader")
            page.get_by_label("Password").fill(password)
            page.get_by_role("button", name="Open workspace").click()
            page.locator("input[type=file]").set_input_files(
                {"name": "guide.pdf", "mimeType": "application/pdf", "buffer": pdf}
            )
            expect(page.get_by_text("Ready · 1 passages")).to_be_visible(timeout=20000)
            page.get_by_label("Ask a question").fill(
                "When does Orchid registration close?"
            )
            page.get_by_label("Ask a question").press("Enter")
            page.locator("summary").click()
            expect(page.locator("blockquote")).to_contain_text("Friday")
            expect(page.locator("summary")).to_contain_text("Page 1")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.once("dialog", lambda dialog: dialog.accept())
            page.get_by_role("button", name="Delete guide.pdf").click()
            expect(page.get_by_text("No documents yet.")).to_be_visible()
            page.get_by_role("button", name="Sign out").click()
            expect(page.get_by_label("Username")).to_be_visible()
            print("BROWSER PASS", width)
        browser.close()


def run():
    os.environ.update(
        SECRET_KEY=secrets.token_hex(32),
        LOCAL_SQLITE="browser-" + secrets.token_hex(6) + ".sqlite3",
        EXTRACTIVE_ONLY="1",
        DJANGO_SETTINGS_MODULE="runtime",
    )
    import main
    from benchmark import child, start
    from django.core.management import call_command
    from fastapi.staticfiles import StaticFiles

    call_command("migrate", run_syncdb=True, verbosity=0)
    password = secrets.token_urlsafe()
    main.User.objects.create_user("reader", password=password)
    main.app.mount("/", StaticFiles(directory="../frontend/dist", html=True))
    with ExitStack() as stack:
        url = start(stack, main.app)
        child(stack, "worker.py")
        subprocess.run(
            [
                os.getenv("PLAYWRIGHT_PYTHON", sys.executable),
                str(Path(__file__)),
                "--client",
                url,
            ],
            input=password,
            text=True,
            check=True,
            timeout=120,
        )


if __name__ == "__main__":
    if "--client" in sys.argv:
        check(sys.argv[-1], sys.stdin.read())
    else:
        run()
