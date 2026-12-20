"""Watches GA6 'The chart without a CSV' and solves it when it opens.
Uses a Chrome window that you sign in to yourself."""
import base64, json, os, re, subprocess, sys, time
import requests
from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
env_path = os.path.join(HERE, ".env")
if os.path.exists(env_path):
    for row in open(env_path):
        if "=" in row and not row.startswith("#"):
            k, v = row.strip().split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())
URL = os.getenv("GA6_URL", "https://exam.sanand.workers.dev/tds-2026-09-ga6")
HOOK = """window.__drawn=new Set();
for(const m of ['fillText','strokeText']){
  const f=CanvasRenderingContext2D.prototype[m];
  CanvasRenderingContext2D.prototype[m]=function(t,...a){window.__drawn.add(String(t));return f.call(this,t,...a)};
}"""
TEXT = """() => [document.body.innerText,
 ...[...document.querySelectorAll('svg title, svg text')].map(e => e.textContent),
 ...[...document.querySelectorAll('[aria-label]')].map(e => e.getAttribute('aria-label')),
 ...[...document.querySelectorAll('[title]')].map(e => e.getAttribute('title')),
 ...(window.__drawn || [])].join('\\n')"""


def notify(note):
    print(time.strftime("%H:%M:%S"), note, flush=True)
    if sys.platform == "darwin":
        subprocess.run(["afplay", "/System/Library/Sounds/Glass.aiff"])


def card(page):
    return page.locator(".card", has_text="The chart without a CSV").last


def best(text):
    m = re.search(r"Best score:\s*([\d.]+)", text)
    return float(m.group(1)) if m else 0.0


def lines(page):
    out = []
    for frame in page.frames:
        try:
            out += frame.evaluate(TEXT).split("\n")
        except Exception:
            pass
    return [x.strip() for x in out if x and x.strip()]


def collect(context, page):
    link = card(page).locator("a", has_text=re.compile("chart", re.I))
    href = link.first.get_attribute("href") if link.count() else None
    tab, data = context.new_page(), []

    def keep(r):
        if r.request.resource_type in ("xhr", "fetch", "document"):
            try:
                data.append(r.url.split("?")[0] + " " + r.text()[:8000])
            except Exception:
                pass

    tab.on("response", keep)
    tab.add_init_script(HOOK)
    tab.goto(requests.compat.urljoin(page.url, href) if href else page.url)
    tab.wait_for_timeout(4000)
    start, hover, shots = lines(tab), {}, []
    def snap(label):
        if len(shots) < 18:
            img = tab.screenshot(type="jpeg", quality=85)
            shots.append((label, base64.b64encode(img).decode()))

    def record_diff(prefix=""):
        changed = False
        for line in lines(tab):
            if line not in start:
                key = f"{prefix}{line}" if prefix else line
                if key not in hover:
                    hover[key] = 1
                    changed = True
        return changed

    def click_controls(prefix=""):
        for btn in tab.locator("button, [role='button'], [role='tab']").all():
            try:
                label = (btn.inner_text() or "").strip()
                if not label or len(label) > 30:
                    continue
                if re.search(r"logout|sign|save|check|submit|close|menu|theme", label, re.I):
                    continue
                if btn.is_visible():
                    btn.click(timeout=1500)
                    tab.wait_for_timeout(200)
                    tag = f"{prefix}{label}"
                    changed = record_diff(f"[{tag}] ")
                    if changed or re.search(r"\bD\d+\b|day|week|point", label, re.I):
                        snap(tag)
            except Exception:
                pass

    click_controls()
    for sel in tab.locator("select").all():
        try:
            opts = [o.get_attribute("value") or o.inner_text() for o in sel.locator("option").all()]
            for opt in opts:
                try:
                    sel.select_option(opt, timeout=1500)
                    tab.wait_for_timeout(250)
                    record_diff(f"[{opt}] ")
                    snap(f"select:{opt}")
                    click_controls(f"{opt} | ")
                except Exception:
                    pass
        except Exception:
            pass

    shapes = [s.bounding_box() for s in tab.locator("svg, canvas").all()]
    shapes = [b for b in shapes if b and b["width"] > 200]
    if shapes:
        b = max(shapes, key=lambda s: s["width"] * s["height"])
        tab.mouse.wheel(0, b["y"] - 80)
        tab.wait_for_timeout(500)
        b = max((s.bounding_box() for s in tab.locator("svg, canvas").all()
                 if s.bounding_box()), key=lambda s: s["width"] * s["height"])
        for fy in (0.15, 0.30, 0.45, 0.60, 0.72, 0.82, 0.90):
            for i in range(60):
                tab.mouse.move(b["x"] + b["width"] * i / 59, b["y"] + b["height"] * fy)
                tab.wait_for_timeout(20)
                record_diff()
    shot = base64.b64encode(tab.screenshot(full_page=True)).decode()
    shots.append(("final_full_page", shot))
    evidence = ("PAGE TEXT:\n" + "\n".join(start)[:8000] +
                "\nINTERACTIVE / HOVER TEXT (most reliable):\n" + "\n".join(hover)[:25000] +
                "\nNETWORK (may contain decoys):\n" + "\n".join(data)[:15000])
    tab.close()
    return evidence, shots


def ask(prompt, shots):
    content = [{"type": "text", "text": prompt}]
    for label, b64 in shots:
        mime = "image/png" if label == "final_full_page" else "image/jpeg"
        content.append({"type": "text", "text": f"Screenshot ({label}):"})
        content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
    r = requests.post(
        "https://aipipe.org/openai/v1/chat/completions",
        headers={"Authorization": "Bearer " + os.environ["AIPIPE_TOKEN"]},
        json={"model": os.getenv("GA6_MODEL", "gpt-4.1"),
              "response_format": {"type": "json_object"},
              "messages": [{"role": "user", "content": content}]},
        timeout=180)
    r.raise_for_status()
    return json.loads(r.json()["choices"][0]["message"]["content"])


def publish(files):
    repo, sha = os.environ["GITHUB_REPO"], None
    head = {"Authorization": "Bearer " + os.environ["GITHUB_TOKEN"]}
    for name in sorted(files, key=lambda n: n == "report.json"):  # report.json last
        api = f"https://api.github.com/repos/{repo}/contents/{name}"
        old = requests.get(api, headers=head, timeout=30)
        body = {"message": "Update " + name,
                "content": base64.b64encode(files[name].encode()).decode()}
        if old.ok:
            body["sha"] = old.json()["sha"]
        r = requests.put(api, headers=head, json=body, timeout=30)
        r.raise_for_status()
        sha = r.json()["commit"]["sha"]
    return sha


def solve(context, page):
    notify("Chart is OPEN. Working on it.")
    start = best(card(page).inner_text())
    question = card(page).inner_text()
    evidence, shots = collect(context, page)
    code = open(__file__).read()
    feedback = ""
    for attempt in range(4):
        reply = ask(
            "Solve this graded chart question exactly as its instructions say. "
            f"My public GitHub repo is {os.environ['GITHUB_REPO']}. Return JSON: "
            '{"files": {"filename": "full text"}, "submit": "link to submit, with {SHA} '
            'where the commit hash goes"}. Read exact values from the screenshots (including '
            "any value shown as an image) and never invent or round a value. Put {CODE} ONLY in "
            "extract.txt if extraction code is needed; never put {CODE} inside report.json.\nQUESTION:\n" + question +
            "\n" + evidence + feedback, shots)
        files = {n: t if isinstance(t, str) else json.dumps(t, indent=2)
                 for n, t in reply["files"].items()}
        files = {n: (t if n == "report.json" else t.replace("{CODE}", code)) for n, t in files.items()}
        print("Submitting report.json:", files.get("report.json", "")[:300], flush=True)
        for secret in (os.environ["GITHUB_TOKEN"], os.environ["AIPIPE_TOKEN"]):
            assert not any(secret in t for t in files.values()), "secret in files"
        link = reply["submit"].replace("{SHA}", publish(files))
        box = card(page).locator("input[type=url], input[type=text], textarea, input:not([type])")
        box.first.fill(link)
        card(page).get_by_role("button", name="Check", exact=True).click()
        page.wait_for_timeout(25000)
        result = card(page).inner_text()
        notify(f"Attempt {attempt + 1}: best score {best(result)} | hover lines: {len(evidence.splitlines())}")
        if best(result) >= 1 or "No chart currently available" in result:
            break
        print("Grader feedback:", result[-500:].replace("\n", " | "), flush=True)
        feedback = "\nYOUR LAST ANSWER WAS NOT FULL MARKS. GRADER SAYS:\n" + result[-2000:]
        question = result
    if best(card(page).inner_text()) > start:
        page.get_by_role("button", name="Save", exact=True).first.click()
        notify("Clicked Save. Please confirm the saved score.")
    else:
        notify("No score gained. Check the GA6 page if it is still open.")


def main():
    storage_json = os.getenv("GA6_STORAGE_STATE", "").strip()
    with sync_playwright() as p:
        browser = None
        if storage_json:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(storage_state=json.loads(storage_json))
        else:
            context = p.chromium.connect_over_cdp("http://127.0.0.1:9222").contexts[0]
        try:
            page = next((t for t in context.pages if t.url.startswith(URL)), None)
            if page is None:
                page = context.new_page()
                page.goto(URL)
            if sys.argv[1:] == ["check"]:
                print(card(page).inner_text(timeout=15000))
                return
            notify("Watching GA6. Press Ctrl+C to stop.")
            done = False  # one solving session per opening
            while True:
                try:
                    text = card(page).inner_text(timeout=15000)
                    is_open = "Best score" in text and "No chart currently available" not in text
                    if not is_open:
                        done = False
                    elif not done and best(text) < 1:
                        solve(context, page)
                        done = True
                except Exception as e:
                    notify(f"Problem: {type(e).__name__}: {str(e)[:300]}. Check you are signed in.")
                    try:
                        page.reload()
                    except Exception:
                        pass
                time.sleep(30)
        finally:
            if browser is not None:
                browser.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Stopped.")
