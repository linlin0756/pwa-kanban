from __future__ import annotations

import json
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parent
SCREENSHOT = ROOT / "verification-mobile.png"


def main() -> None:
    console_errors: list[str] = []
    page_errors: list[str] = []
    edge_path = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
    launch_options = {
        "headless": True,
        "args": ["--no-proxy-server", "--disable-extensions"],
    }
    if edge_path.is_file():
        launch_options["executable_path"] = str(edge_path)

    with sync_playwright() as playwright:
        with urlopen("http://127.0.0.1:8767/index.html", timeout=10) as response:
            print("HTTP_CHECK", response.status, len(response.read()), "bytes")

        browser = playwright.chromium.launch(**launch_options)
        context = browser.new_context(
            viewport={"width": 390, "height": 844},
            device_scale_factor=2,
            is_mobile=True,
            has_touch=True,
        )
        page = context.new_page()
        page.on(
            "console",
            lambda message: console_errors.append(message.text)
            if message.type == "error"
            else None,
        )
        page.on("pageerror", lambda error: page_errors.append(str(error)))

        page.goto("http://localhost:8767/index.html", wait_until="networkidle")
        page.wait_for_function(
            "() => document.querySelector('#kpiAmount')?.textContent.trim() !== '--'",
            timeout=20_000,
        )
        page.wait_for_function(
            "() => [...document.querySelectorAll('.chart canvas')].filter(canvas => canvas.width > 0).length === 4",
            timeout=20_000,
        )

        page.get_by_role("tab", name="费用结构").click()
        page.wait_for_timeout(150)
        page.get_by_role("tab", name="渠道明细").click()
        page.wait_for_timeout(150)

        metrics = page.evaluate(
            """() => ({
              title: document.title,
              kpiAmount: document.querySelector('#kpiAmount')?.textContent.trim(),
              kpiSubs: document.querySelector('#kpiSubs')?.textContent.trim(),
              kpiFee: document.querySelector('#kpiFee')?.textContent.trim(),
              kpiRate: document.querySelector('#kpiRate')?.textContent.trim(),
              kpiVisit: document.querySelector('#kpiVisit')?.textContent.trim(),
              overview: document.querySelector('#overviewNote')?.innerText.trim(),
              funnelMeta: document.querySelector('#funnelMeta')?.textContent.trim(),
              monthlyRows: document.querySelectorAll('#monthlyBody tr').length,
              feeRows: document.querySelectorAll('#feeBody tr').length,
              channelRows: document.querySelectorAll('#channelBody tr').length,
              chartCanvases: [...document.querySelectorAll('.chart canvas')]
                .filter(canvas => canvas.width > 0).length,
              horizontalOverflow: document.documentElement.scrollWidth > window.innerWidth
            })"""
        )
        page.screenshot(path=str(SCREENSHOT), full_page=True)

        page.wait_for_function(
            "() => navigator.serviceWorker && navigator.serviceWorker.controller",
            timeout=20_000,
        )
        context.set_offline(True)
        page.reload(wait_until="domcontentloaded")
        page.wait_for_function(
            "() => document.querySelector('#kpiAmount')?.textContent.trim() !== '--'",
            timeout=20_000,
        )
        page.wait_for_function(
            "() => [...document.querySelectorAll('.chart canvas')].filter(canvas => canvas.width > 0).length === 4",
            timeout=20_000,
        )
        offline_metrics = page.evaluate(
            """() => ({
              kpiAmount: document.querySelector('#kpiAmount')?.textContent.trim(),
              kpiVisit: document.querySelector('#kpiVisit')?.textContent.trim(),
              chartCanvases: [...document.querySelectorAll('.chart canvas')]
                .filter(canvas => canvas.width > 0).length
            })"""
        )
        context.set_offline(False)
        browser.close()

    result = {
        "online": metrics,
        "offline": offline_metrics,
        "screenshot": str(SCREENSHOT),
        "consoleErrors": console_errors,
        "pageErrors": page_errors,
    }
    print("VERIFY_RESULT", json.dumps(result, ensure_ascii=False))

    expected = {
        "kpiAmount": "6.54",
        "kpiSubs": "615",
        "kpiVisit": "9,572",
        "monthlyRows": 12,
        "feeRows": 6,
        "channelRows": 6,
        "chartCanvases": 4,
        "horizontalOverflow": False,
    }
    for key, value in expected.items():
        if metrics.get(key) != value:
            raise AssertionError(f"{key}: expected {value!r}, got {metrics.get(key)!r}")
    if metrics["kpiFee"] in {"--", ""} or metrics["kpiRate"] in {"--", ""}:
        raise AssertionError("费用或费率 KPI 未更新")
    if offline_metrics != {"kpiAmount": "6.54", "kpiVisit": "9,572", "chartCanvases": 4}:
        raise AssertionError(f"离线数据或图表未正确回退：{offline_metrics!r}")
    if console_errors or page_errors:
        raise AssertionError(f"浏览器错误：{console_errors + page_errors}")

    print("VERIFY_OK")


if __name__ == "__main__":
    main()
