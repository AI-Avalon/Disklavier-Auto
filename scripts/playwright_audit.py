"""Playwright automated visual, anti-AI-slop, zero-overlap, mobile & F10 audit."""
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

from strata.server import create_app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


JS_AUDIT = r"""
() => {
  const issues = [];
  const bg = getComputedStyle(document.body).backgroundColor;
  if (bg !== "rgb(24, 24, 27)") {
    issues.push("body background not flat #18181B: " + bg);
  }

  document.querySelectorAll("header, section, main, .flat-btn, .flat-select, .flat-link, .arc-step, .pedal-track").forEach((el) => {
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

  document.querySelectorAll("h1,h2,h3,p,span,strong,button,label,a,select,input").forEach((el) => {
    if ((el.textContent || "").trim() || el.tagName === "INPUT" || el.tagName === "SELECT") {
      checkFontSize(el, 13.0);
    }
  });
  document.querySelectorAll("svg text").forEach((el) => {
    if ((el.textContent || "").trim()) checkFontSize(el, 13.0);
  });

  const svg = document.getElementById("grand-staff-svg");
  const staffSection = document.querySelector(".staff-section");
  const pedalsSection = document.querySelector(".pedals-section");
  if (svg && pedalsSection) {
    const r1 = svg.getBoundingClientRect();
    const r2 = pedalsSection.getBoundingClientRect();
    if (r1.bottom > r2.top + 1) {
      issues.push(`SVG overlaps pedals-section: svg.bottom=${r1.bottom} > pedals.top=${r2.top}`);
    }
  }
  if (svg && staffSection) {
    const r1 = svg.getBoundingClientRect();
    const r2 = staffSection.getBoundingClientRect();
    if (r1.right > r2.right + 2) {
      issues.push(`SVG exceeds staff-section width: svg.right=${r1.right} > section.right=${r2.right}`);
    }
  }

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
    svgPrimitives: document.querySelectorAll("#grand-staff-svg path, #grand-staff-svg rect, #grand-staff-svg circle").length,
    kbdKeys: document.querySelectorAll("#keyboard-svg rect").length,
  };
}
"""


def _launch_browser(p):
    for kwargs in ({"channel": "chrome", "headless": True}, {"channel": "msedge", "headless": True}):
        try:
            return p.chromium.launch(**kwargs)
        except Exception as exc:  # noqa: BLE001
            _ = exc
    return p.chromium.launch(headless=True)


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    img_dir = root / "docs" / "images"
    img_dir.mkdir(parents=True, exist_ok=True)

    api_port = _free_port()
    app = create_app(connect_midi=False)
    config = uvicorn.Config(app, host="127.0.0.1", port=api_port, log_level="warning")
    server = uvicorn.Server(config)
    threading.Thread(target=server.run, daemon=True).start()

    demo_port = _free_port()
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root / "web-demo"))

    class QuietTCP(socketserver.ThreadingTCPServer):
        allow_reuse_address = True

    httpd = QuietTCP(("127.0.0.1", demo_port), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    time.sleep(1.0)
    live_url = f"http://127.0.0.1:{api_port}"
    demo_url = f"http://127.0.0.1:{demo_port}"

    report: dict = {"live": {}, "web_demo": {}}
    console_errors: list[str] = []
    page_errors: list[str] = []
    http_errors: list[str] = []

    try:
        with sync_playwright() as p:
            browser = _launch_browser(p)

            def _attach_listeners(page) -> None:
                page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
                page.on("pageerror", lambda err: page_errors.append(str(err)))
                page.on(
                    "response",
                    lambda res: http_errors.append(f"{res.status} {res.url}") if res.status >= 400 else None,
                )

            # 1. Live Studio UI audit (1920x1080, interactive clicks, F10, 1366x768, 390x844)
            ctx = browser.new_context(viewport={"width": 1920, "height": 1080})
            page = ctx.new_page()
            _attach_listeners(page)
            page.goto(live_url, wait_until="networkidle")
            page.wait_for_selector("#grand-staff-svg")

            # Start demo, wait for a few frames, switch audio Solo/Full & mode
            page.click("#btn-demo-toggle")
            time.sleep(1.6)
            page.click("#btn-audio-toggle")
            time.sleep(0.25)
            page.click("#btn-audio-toggle")
            page.select_option("#mode-select", "MAC_LOCAL_ONLY")
            time.sleep(0.25)

            audit_1920 = page.evaluate(JS_AUDIT)
            report["live"]["desktop_1920x1080"] = audit_1920
            page.screenshot(path=str(img_dir / "desktop_1920x1080.png"), full_page=True)

            # Grand staff closeup
            staff_el = page.locator(".staff-section")
            staff_el.screenshot(path=str(img_dir / "grand_staff_closeup.png"))

            # F10 stage projection mode
            page.keyboard.press("F10")
            time.sleep(0.3)
            audit_f10 = page.evaluate(JS_AUDIT)
            report["live"]["stage_f10_1920x1080"] = audit_f10
            page.screenshot(path=str(img_dir / "stage_f10_1920x1080.png"), full_page=True)
            page.keyboard.press("F10")
            time.sleep(0.2)

            # Panic test
            page.click("#btn-panic")
            time.sleep(0.2)

            # 1366x768 laptop
            page.set_viewport_size({"width": 1366, "height": 768})
            time.sleep(0.35)
            audit_1366 = page.evaluate(JS_AUDIT)
            report["live"]["desktop_1366x768"] = audit_1366
            page.screenshot(path=str(img_dir / "desktop_1366x768.png"), full_page=True)

            # 390x844 mobile
            page.set_viewport_size({"width": 390, "height": 844})
            time.sleep(0.35)
            audit_mobile = page.evaluate(JS_AUDIT)
            report["live"]["mobile_390x844"] = audit_mobile
            page.screenshot(path=str(img_dir / "mobile_390x844.png"), full_page=True)
            ctx.close()

            # 2. Static web-demo audit (1920x1080 and 390x844)
            d_ctx = browser.new_context(viewport={"width": 1920, "height": 1080})
            d_page = d_ctx.new_page()
            _attach_listeners(d_page)
            d_page.goto(demo_url, wait_until="networkidle")
            d_page.wait_for_selector("#grand-staff-svg")

            # Test scrubber and Solo/Full A/B toggle and scenario switching
            d_page.fill("#time-scrubber", "10.5")
            d_page.dispatch_event("#time-scrubber", "input")
            time.sleep(0.25)
            d_page.click("#btn-ab-toggle")
            time.sleep(0.2)
            d_page.click("#btn-ab-toggle")
            time.sleep(0.2)

            audit_demo_1920 = d_page.evaluate(JS_AUDIT)
            report["web_demo"]["desktop_1920x1080"] = audit_demo_1920
            d_page.screenshot(path=str(img_dir / "web_demo_1920x1080.png"), full_page=True)

            d_page.set_viewport_size({"width": 390, "height": 844})
            time.sleep(0.35)
            audit_demo_mobile = d_page.evaluate(JS_AUDIT)
            report["web_demo"]["mobile_390x844"] = audit_demo_mobile
            d_ctx.close()

            browser.close()
    finally:
        server.should_exit = True
        httpd.shutdown()

    report["console_errors"] = console_errors
    report["page_errors"] = page_errors
    report["http_errors"] = http_errors

    print(json.dumps(report, ensure_ascii=False, indent=2))

    failures: list[str] = []
    if console_errors:
        failures.append(f"console_errors: {console_errors}")
    if page_errors:
        failures.append(f"page_errors: {page_errors}")
    if http_errors:
        failures.append(f"http_errors: {http_errors}")

    for group in ("live", "web_demo"):
        for vp_name, res in report[group].items():
            if res["issues"]:
                failures.append(f"{group}.{vp_name} issues: {res['issues']}")
            if res["overflowX"] > 0:
                failures.append(f"{group}.{vp_name} horizontal overflow: {res['overflowX']}px")
            if res["svgPrimitives"] < 15:
                failures.append(f"{group}.{vp_name} Grand Staff SVG missing primitives: {res['svgPrimitives']}")
            if res["kbdKeys"] != 88:
                failures.append(f"{group}.{vp_name} keyboard keys != 88: {res['kbdKeys']}")

    if failures:
        print("\n[FAIL] Playwright audit detected issues:")
        for fl in failures:
            print("  -", fl)
        return 1

    print("\n[PASS] Playwright zero-defect visual & responsive audit passed (0 issues, 0 overflow, 0 errors).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
