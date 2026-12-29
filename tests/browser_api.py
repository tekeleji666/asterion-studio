"""Production UI against an isolated HTTP transport. Never call a provider in CI."""

import os
from contextlib import contextmanager

from browser_iteration import HEADERS, assert_fits, click
from browser_smoke import server
from playwright.sync_api import expect, sync_playwright

from asterion import Assessment, Extension


@contextmanager
def workspace(folder, extensions=(), replies=None):
    calls, issues = [], []
    with (
        server(folder, calls, extensions, replies=replies, external_executors=False) as url,
        sync_playwright() as pw,
    ):
        browser = pw.chromium.launch(channel=os.getenv("ASTERION_TEST_BROWSER") or None)
        try:
            page = browser.new_page(locale="zh-CN", viewport={"width": 1360, "height": 868})
            page.set_default_timeout(5500)

            def restrict(route):
                if route.request.url.startswith(url + "/"):
                    route.continue_()
                else:
                    issues.append("unexpected external request")
                    route.abort()

            page.on("pageerror", lambda error: issues.append(str(error)))
            page.route("**/*", restrict)
            page.goto(url)
            expect(page.locator("#instructions")).to_be_visible()
            yield page, calls, url
            assert not issues
        finally:
            browser.close()


def configure(p):
    expect(p.locator("#secret")).to_be_visible()
    p.fill("#address", "https://provider.example/v1")
    p.fill("#model", "writer")
    p.fill("#secret", "test-only-input")
    p.locator(".roles summary").click()
    p.fill("#planner", "planner")
    p.fill("#reviewer", "reviewer")
    click(p, "save-settings")
    expect(p.locator("#sheet")).not_to_be_visible()
    expect(p.locator("#execute-task")).to_contain_text("运行任务")


def test_requires_configuration_and_confirmation(tmp_path):
    with workspace(tmp_path / "studio") as (p, calls, url):
        expect(p.locator("#extension")).to_have_count(0)
        expect(p.locator("#execute-task")).to_contain_text("配置 API")
        expect(p.locator("#content")).not_to_contain_text("交接")
        expect(p.locator("#content")).not_to_contain_text("本机求解")
        p.fill("#instructions", "Process the provided document.")
        click(p, "run")
        expect(p.locator("#secret")).to_be_visible()
        p.keyboard.press("Escape")
        p.press("#instructions", "Control+Enter")
        configure(p)
        expect(p.locator("#instructions")).to_have_value("Process the provided document.")
        expect(p.locator("#link-model")).to_contain_text("provider.example")
        for width in (320, 390, 715, 1180):
            p.set_viewport_size({"width": width, "height": 850})
            assert_fits(p)
        click(p, "run")
        for text in ("planner", "writer", "reviewer", "provider.example", "17"):
            expect(p.locator("#sheet")).to_contain_text(text)
        assert not calls and not p.request.get(url + "/api/runs", headers=HEADERS).json()
        click(p, "send")
        expect(p.locator(".result-title")).to_contain_text("已完成", timeout=12500)
        assert calls == ["planner", "writer", "reviewer", "writer", "reviewer"]
        p.locator("#request-log summary").click()
        expect(p.locator("#request-log li")).to_have_count(5)
        expect(p.locator("#request-log li").first).to_contain_text("第 2 轮 · 复核")
        expect(p.locator("#request-log li").last).to_contain_text("planner")
        expect(p.locator("#request-log li").last).to_contain_text("5 Token")
        expect(p.locator("#request-log")).to_contain_text("ms")
        expect(p.locator("#request-log")).not_to_contain_text("test-only-input")
        expect(p.locator("#reply")).to_have_count(0)
        p.set_viewport_size({"width": 320, "height": 800})
        assert_fits(p)


def test_api_accepts_plugin_without_invoking_solver(tmp_path):
    def fail(*args):
        raise AssertionError("Unexpected local solve")

    extension = Extension(
        "measure", "1", "独立验收", lambda *_: Assessment(score=42), metric="得分", solve=fail
    )
    with workspace(tmp_path / "studio", [extension], ["ready"]) as (p, calls, url):
        assert p.locator("#extension option").evaluate_all("opts => opts.map(o => o.value)") == [
            "api:",
            "api:measure@1",
        ]
        p.select_option("#extension", "api:measure@1")
        p.locator('[data-act="mode"][data-id="direct"]').click()
        p.fill("#instructions", "Process input")
        click(p, "run")
        configure(p)
        click(p, "run")
        expect(p.locator("#sheet")).to_contain_text("最多发起 1 次请求")
        click(p, "send")
        expect(p.locator(".result-title")).to_contain_text("已完成", timeout=12000)
        expect(p.locator(".score")).to_have_text("42")
        assert calls == ["writer"]
        run = p.request.get(url + "/api/runs", headers=HEADERS).json()[0]
        assert run["engine"] == "api" and run["requests"] == 1


def test_run_rechecks_connection_changed_by_another_tab(tmp_path):
    with workspace(tmp_path / "studio") as (page, calls, url):
        page.fill("#instructions", "Keep this draft.")
        expect(page.locator("#execute-task")).to_contain_text("配置 API")
        endpoint = url + "/api/settings"
        cfg = {"base_url": "https://provider.example/v1", "model": "writer", "key": "only-for-tests"}
        assert page.request.put(endpoint, headers=HEADERS, data=cfg).ok
        click(page, "run")
        expect(page.locator('[data-act="send"]')).to_be_visible()
        expect(page.locator("#sheet")).to_contain_text("provider.example")
        page.keyboard.press("Escape")
        assert page.request.delete(endpoint, headers=HEADERS).ok
        click(page, "run")
        expect(page.locator("#secret")).to_be_visible()
        expect(page.locator('[data-act="send"]')).to_have_count(0)
        page.keyboard.press("Escape")
        expect(page.locator("#instructions")).to_have_value("Keep this draft.")
        assert not calls and not page.request.get(url + "/api/runs", headers=HEADERS).json()
