"""Playwright automated visual, 5-design-rule, zero-overlap, mobile & F10 audit."""
from __future__ import annotations

import functools
import http.server
import json
import socket
import socketserver
import threading
import time
from pathlib import Path

import uvicorn
from playwright.sync_api import sync_playwright

from strata_piano.server import create_app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


JS_AUDIT = r"""
() => {
  const issues = [];
  const bg = getComputedStyle(document.body).backgroundColor;
  if (bg !== "rgb(28, 28, 30)") {
    issues.push("body background not flat #1C1C1E: " + bg);
  }

  // Rule 1 & 2: zero 4-sided borders, zero box-shadows, zero gradients on visible sections/cards
  document.querySelectorAll("header, section, .control-group, .chord-step, .status-tag").forEach((el) => {
    const cs = getComputedStyle(el);
    if (cs.display === "none") return;
    if (cs.boxShadow && cs.boxShadow !== "none") {
      issues.push("box-shadow found on " + (el.id || el.className) + ": " + cs.boxShadow);
    }
    const bt = parseFloat(cs.borderTopWidth) || 0;
    const br = parseFloat(cs.borderRightWidth) || 0;
    const bb = parseFloat(cs.borderBottomWidth) || 0;
    const bl = parseFloat(cs.borderLeftWidth) || 0;
    if (bt > 0 && br > 0 && bb > 0 && bl > 0) {
      issues.push("4-sided border found on " + (el.id || el.className));
    }
    if ((cs.backgroundImage || "").includes("gradient")) {
      issues.push("gradient found on " + (el.id || el.className));
    }
  });

  // Rule 3: geometric ::before backgrounds on strata-band
  const bands = Array.from(document.querySelectorAll(".strata-band"));
  bands.forEach((b, idx) => {
    const beforeBg = getComputedStyle(b, "::before").backgroundImage;
    if (!beforeBg || beforeBg === "none") {
      issues.push("missing geometric ::before on band index " + idx);
    }
  });

  // Rule 5: all visible text >= 13px (HTML and SVG <text>)
  const checkFontSize = (el, minPx) => {
    const cs = getComputedStyle(el);
    if (cs.display === "none" || cs.visibility === "hidden" || parseFloat(cs.opacity) === 0) return;
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;
    const fs = parseFloat(cs.fontSize);
    if (fs < minPx) {
      issues.push(`text < ${minPx}px (${fs}px) on ${el.tagName}.${el.className}: "${(el.textContent || "").trim().slice(0, 24)}"`);
    }
  };
  document.querySelectorAll("h1,h2,h3,p,span,strong,button,label,th,td,select,input").forEach((el) => {
    if ((el.textContent || "").trim() || el.tagName === "INPUT" || el.tagName === "SELECT") {
      checkFontSize(el, 13.0);
    }
  });
  document.querySelectorAll("svg text").forEach((el) => {
    if ((el.textContent || "").trim()) checkFontSize(el, 13.0);
  });

  // Zero overlap between SVG Grand Staff bounding box and adjacent HTML lanes
  const svg = document.getElementById("grand-staff-svg");
  const lanes = document.querySelector(".score-lanes");
  if (svg && lanes) {
    const r1 = svg.getBoundingClientRect();
    const r2 = lanes.getBoundingClientRect();
    if (r1.bottom > r2.top + 1) {
      issues.push(`SVG overlaps score-lanes: svg.bottom=${r1.bottom} > lanes.top=${r2.top}`);
    }
  }

  // Zero overlap among SVG <text> nodes
  const svgTexts = Array.from(document.querySelectorAll("#grand-staff-svg text"))
    .map((el) => ({ el, r: el.getBoundingClientRect(), txt: el.textContent.trim() }))
    .filter((x) => x.txt && x.r.width > 0 && x.r.height > 0);
  for (let i = 0; i < svgTexts.length; i++) {
    for (let j = i + 1; j < svgTexts.length; j++) {
      const a = svgTexts[i].r;
      const b = svgTexts[j].r;
      const overlap = !(a.right <= b.left + 1 || b.right <= a.left + 1 || a.bottom <= b.top + 1 || b.bottom <= a.top + 1);
      if (overlap) {
        issues.push(`SVG text overlap: "${svgTexts[i].txt}" vs "${svgTexts[j].txt}"`);
      }
    }
  }

  const overflowX = document.documentElement.scrollWidth - window.innerWidth;
  return {
    issues,
    overflowX,
    svgCount: document.querySelectorAll("#grand-staff-svg path, #grand-staff-svg rect, #grand-staff-svg circle").length,
  };
}
"""


def _launch_browser(p):
    try:
        return p.chromium.launch(channel="chrome", headless=True)
    except Exception:
        return p.chromium.launch(headless=True)


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    img_dir = root / "docs" / "images"
    img_dir.mkdir(parents=True, exist_ok=True)

    # Start FastAPI live server
    api_port = _free_port()
    app = create_app(start_workers=True)
    config = uvicorn.Config(app, host="127.0.0.1", port=api_port, log_level="warning")
    server = uvicorn.Server(config)
    api_thread = threading.Thread(target=server.run, daemon=True)
    api_thread.start()

    # Start static server for web-demo/
    demo_port = _free_port()
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root / "web-demo"))

    class QuietTCP(socketserver.ThreadingTCPServer):
        allow_reuse_address = True

    httpd = QuietTCP(("127.0.0.1", demo_port), handler)
    demo_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    demo_thread.start()

    time.sleep(1.2)
    live_url = f"http://127.0.0.1:{api_port}"
    demo_url = f"http://127.0.0.1:{demo_port}"

    report = {}
    try:
        with sync_playwright() as p:
            browser = _launch_browser(p)

            # 1. Desktop 1920x1080 + start demo + trigger real notes + closeup
            ctx = browser.new_context(viewport={"width": 1920, "height": 1080})
            page = ctx.new_page()
            console_errors = []
            failed_reqs = []
            page.on("pageerror", lambda e: console_errors.append(str(e)))
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("response", lambda r: failed_reqs.append(f"{r.status} {r.url}") if r.status >= 400 else None)

            page.goto(live_url, wait_until="networkidle")
            page.wait_for_timeout(800)

            # Start demo for 5.2s so Sync-Strata 125B completes a live inference cycle and VexFlow staff fills
            page.click("#btn-demo-start")
            page.wait_for_timeout(5200)
            res_1920 = page.evaluate(JS_AUDIT)
            assert res_1920["svgCount"] > 20, f"VexFlow failed to engrave: {res_1920}"
            assert res_1920["overflowX"] <= 0, f"1920px horizontal overflow: {res_1920['overflowX']}"
            assert not res_1920["issues"], f"1920px design issues: {res_1920['issues']}"
            page.screenshot(path=str(img_dir / "desktop_1920x1080.png"), full_page=True)

            # Grand Staff close-up screenshot
            staff_el = page.locator(".grand-staff-stage")
            staff_el.screenshot(path=str(img_dir / "grand_staff_closeup.png"))

            # F10 Stage Projection mode
            page.keyboard.press("F10")
            page.wait_for_timeout(300)
            is_f10 = page.evaluate("document.body.classList.contains('stage-projection')")
            assert is_f10, "F10 did not activate stage-projection mode"
            page.screenshot(path=str(img_dir / "stage_f10_1920x1080.png"))
            page.keyboard.press("F10")
            page.click("#btn-demo-stop")
            report["desktop_1920"] = res_1920
            ctx.close()

            # 2. Desktop 1366x768
            ctx1366 = browser.new_context(viewport={"width": 1366, "height": 768})
            p1366 = ctx1366.new_page()
            p1366.goto(live_url, wait_until="networkidle")
            p1366.wait_for_timeout(600)
            res_1366 = p1366.evaluate(JS_AUDIT)
            assert res_1366["overflowX"] <= 0, f"1366px overflow: {res_1366['overflowX']}"
            assert not res_1366["issues"], f"1366px issues: {res_1366['issues']}"
            p1366.screenshot(path=str(img_dir / "desktop_1366x768.png"))
            report["desktop_1366"] = res_1366
            ctx1366.close()

            # 3. Mobile 390x844
            ctx_mob = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            pmob = ctx_mob.new_page()
            pmob.goto(live_url, wait_until="networkidle")
            pmob.wait_for_timeout(600)
            res_mob = pmob.evaluate(JS_AUDIT)
            assert res_mob["overflowX"] <= 0, f"Mobile 390px horizontal overflow: {res_mob['overflowX']}"
            assert not res_mob["issues"], f"Mobile design issues: {res_mob['issues']}"
            nav_heights = pmob.evaluate("Array.from(document.querySelectorAll('.mobile-nav button')).map(b => b.getBoundingClientRect().height)")
            assert all(h >= 48 for h in nav_heights), f"Mobile nav tap targets < 48px: {nav_heights}"
            pmob.screenshot(path=str(img_dir / "mobile_390x844.png"))
            report["mobile_390"] = res_mob
            ctx_mob.close()

            # 4. Static web-demo 1920x1080
            ctx_demo = browser.new_context(viewport={"width": 1920, "height": 1080})
            pdemo = ctx_demo.new_page()
            pdemo.on("pageerror", lambda e: console_errors.append(str(e)))
            pdemo.on("response", lambda r: failed_reqs.append(f"{r.status} {r.url}") if r.status >= 400 else None)
            pdemo.goto(demo_url, wait_until="networkidle")
            pdemo.wait_for_timeout(700)
            res_demo = pdemo.evaluate(JS_AUDIT)
            assert res_demo["svgCount"] > 20, f"web-demo VexFlow failed: {res_demo}"
            assert not res_demo["issues"], f"web-demo design issues: {res_demo['issues']}"
            pdemo.screenshot(path=str(img_dir / "web_demo_1920x1080.png"))
            report["web_demo"] = res_demo
            ctx_demo.close()

            browser.close()
            assert not console_errors, f"Console/JS errors detected: {console_errors}"
            assert not failed_reqs, f"HTTP >=400 errors detected: {failed_reqs}"
    finally:
        server.should_exit = True
        httpd.shutdown()

    audit_path = root / "data" / "telemetry" / "playwright_audit_report.json"
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Playwright visual, 5-rule, mobile, F10, and zero-overlap audit PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
