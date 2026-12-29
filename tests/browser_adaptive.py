"""The editor, saved task, worker, selected version and offline report agree."""

import json

from browser_iteration import HEADERS, REVIEW, assert_fits, click, session
from playwright.sync_api import expect

from asterion import Assessment, Extension, import_task


def test_custom_budget_controls_and_package(tmp_path):
    with session(tmp_path, width=390) as (p, calls, origin):
        p.set_input_files(
            "#package-file", {"name": "content.MD", "mimeType": "text/markdown", "buffer": b"first"}
        )
        expect(p.locator("#instructions")).to_have_value("first")
        expect(p.locator("#strategy")).to_have_value("adaptive")
        expect(p.locator("#rounds")).to_have_value("8")
        expect(p.locator("#patience")).to_have_value("3")
        for key, bad, valid in [("rounds", "2.1", "105"), ("patience", "0", "4")]:
            p.fill("#" + key, bad)
            expect(p.locator("#" + key)).to_have_attribute("aria-invalid", "true")
            click(p, "run")
            expect(p.locator("#sheet")).not_to_be_visible()
            expect(p.locator("#" + key)).to_be_focused()
            p.fill("#" + key, valid)
        click(p, "more")
        expect(p.locator("#rounds")).to_have_value("106")
        click(p, "less")
        expect(p.locator("#budget")).to_contain_text("211 次")
        p.select_option("#extension", "manual:")
        click(p, "run")
        expect(p.locator("#sheet")).to_contain_text("211 次交接")
        p.keyboard.press("Escape")
        click(p, "save")
        expect(p.locator("#save-state")).to_contain_text("已保存")
        p.reload()
        p.locator('nav a[href="#tasks"]').click()
        p.locator(".item-link").first.click()
        expect(p.locator("#rounds")).to_have_value("105")
        expect(p.locator("#patience")).to_have_value("4")
        click(p, "export")
        with p.expect_download() as event:
            click(p, "download-package")
        t = import_task("x.zip", event.value.path().read_bytes())
        assert (t.rounds, t.patience, t.strategy) == (105, 4, "adaptive")
        p.select_option("#strategy", "optimize")
        expect(p.locator("#adaptive-box")).not_to_be_visible()
        p.locator('[data-act="mode"][data-id="direct"]').click()
        expect(p.locator("#round-control")).not_to_be_visible()
        expect(p.locator("#budget")).to_contain_text("1 次")
        assert_fits(p)
        assert not calls and not p.request.get(origin + "/api/runs", headers=HEADERS).json()


def test_early_stop_and_report_keep_better_round(tmp_path):
    values = [17, 15, 13, 12, 14, 12]
    ext = Extension(
        "measure",
        "1",
        "评估",
        lambda _t, _c, text: Assessment(score=int(text)),
        metric="成本",
        direction="min",
        solve=lambda _t, _c, versions: str(values[len(versions)]),
    )
    with session(tmp_path, [ext]) as (p, calls, origin):
        p.fill("#instructions", "minimize")
        p.fill("#rounds", "40")
        p.fill("#patience", "3")
        p.select_option("#extension", "local:measure@1")
        p.fill("#min_delta", "2")
        expect(p.locator("#process-text")).to_contain_text("累计改进不足 2")
        click(p, "run")
        expect(p.locator("#sheet")).to_contain_text("40 轮")
        click(p, "send")
        expect(p.locator(".result-title")).to_contain_text("已完成")
        expect(p.locator(".finish-info")).to_contain_text("连续 3 轮")
        expect(p.locator(".finish-info")).to_contain_text("少用 34 轮")
        expect(p.locator(".version-row button")).to_have_count(6)
        expect(p.locator("#answer")).to_have_text("12")
        expect(p.locator(".version-row [aria-pressed=true]")).to_contain_text("第 4 轮")
        expect(p.locator(".round-note")).to_contain_text("累计改进")
        for width in (320, 390, 768, 1280):
            p.set_viewport_size({"width": width, "height": 840})
            p.locator('[data-act="version"][data-id="6"]').click()
            expect(p.locator(".round-note")).to_contain_text("连续 3 / 3")
            assert_fits(p)
            p.locator('[data-act="version"][data-id="4"]').click()
        expect(p.locator(".trajectory")).to_contain_text("首次通过 17 → 最佳 12")
        p.select_option("#round-picker", "1")
        expect(p.locator("#answer")).to_have_text("17")
        p.select_option("#round-picker", "4")
        expect(p.locator("#answer")).to_have_text("12")
        uid = p.url.split("/")[-1]
        data = p.request.get(origin + "/api/runs/" + uid, headers=HEADERS).json()
        assert data["best"] == 4 and data["stop_reason"] == "stalled" and not calls
        click(p, "receipt")
        with p.expect_download() as event:
            click(p, "download-receipt")
        html = event.value.path().read_text(encoding="utf8")
        assert "已生成 6 / 40 轮" in html and "连续多轮无显著改进" in html
        assert "小幅改进" in html and "继续" in html
        click(p, "use-again")
        click(p, "replace")
        expect(p.locator("#min_delta")).to_have_value("2")
        expect(p.locator("#rounds")).to_have_value("40")


def test_automatic_api_blocks_on_missing_input_after_one_review(tmp_path):
    verdict = json.loads(REVIEW)
    verdict.update(next_action="blocked", verdicts=[False], suggestion="missing identifier")
    with session(tmp_path, replies=["plan", "draft", json.dumps(verdict)]) as (p, calls, origin):
        cfg = {"base_url": "https://provider.example/v1", "model": "writer", "key": "mock"}
        assert p.request.put(origin + "/api/settings", headers=HEADERS, data=cfg).ok
        p.fill("#instructions", "invite")
        p.fill("#rounds", "12")
        click(p, "run")
        expect(p.locator("#sheet")).to_contain_text("最多发起 25 次")
        click(p, "send")
        expect(p.locator(".result-title")).to_contain_text("待检查")
        expect(p.locator(".finish-info")).to_contain_text("缺少必要信息")
        expect(p.locator(".round-note")).to_contain_text("补充信息")
        expect(p.locator(".suggestion")).to_contain_text("missing identifier")
        assert calls == ["writer"] * 3
