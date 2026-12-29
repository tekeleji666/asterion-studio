"""Opt-in browser checks of the feedback loop, including narrow viewports."""

import json
import os
from contextlib import contextmanager

from browser_smoke import server
from playwright.sync_api import expect, sync_playwright

from asterion import Assessment, Extension

HEADERS = {"X-Asterion": "1"}
REVIEW = json.dumps(
    {"verdicts": [True], "summary": "checked", "suggestion": "", "notes": ["checked separately"]}
)


@contextmanager
def session(tmp_path, extensions=(), *, replies=None, width=1280):
    calls, errors = [], []
    with (
        server(tmp_path / "data", calls, extensions, replies=replies) as origin,
        sync_playwright() as pw,
    ):
        browser = pw.chromium.launch(channel=os.getenv("ASTERION_TEST_BROWSER") or None)
        try:
            page = browser.new_page(locale="zh-CN", viewport={"width": width, "height": 820})
            page.on("pageerror", lambda exc: errors.append(str(exc)))

            def offline(route):
                if route.request.url.startswith((origin + "/", "blob:", "data:")):
                    route.continue_()
                else:
                    errors.append("external request")
                    route.abort()

            page.route("**/*", offline)
            page.set_default_timeout(6500)
            page.goto(origin)
            expect(page.locator("#instructions")).to_be_visible()
            yield page, calls, origin
            assert not errors
        finally:
            browser.close()


def click(page, name):
    page.locator(f'[data-act="{name}"]').first.click()


def hand(page, stage, text):
    expect(page.locator(".handoff h2")).to_contain_text(stage)
    expect(page.locator("#reply")).to_have_value("")
    page.fill("#reply", text)
    click(page, "reply")


def assert_fits(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1")


def test_manual_feedback_approval_and_new_draft(tmp_path):
    with session(tmp_path, width=390) as (p, calls, origin):
        p.fill("#instructions", "通知客户会议时间")
        p.fill("#criteria", "包含时区")
        p.check("#confirm_unverified")
        p.select_option("#extension", "manual:")
        p.fill("#rounds", "2")  # Exhaust the budget after one explicit revision.
        click(p, "save")
        expect(p.locator("#save-state")).to_contain_text("已保存")
        click(p, "run")
        click(p, "send")
        hand(p, "规划", "identify zone")
        hand(p, "生成", "早上九点")
        hand(p, "复核", REVIEW)
        expect(p.locator(".finish-info")).to_contain_text("人工核对")
        assert_fits(p)
        click(p, "decide")
        p.select_option("[data-judgment]", "no")
        p.fill("#reason", "私下核验单据标识")
        click(p, "record-decision")
        expect(p.locator(".history")).to_contain_text("私下核验单据标识")
        click(p, "revise")
        expect(p.locator("#revision-input")).to_have_value("")
        expect(p.locator("#sheet")).to_contain_text("0 次模型请求")
        assert "私下核验单据标识" not in p.locator("#sheet").inner_text()
        click(p, "submit-revision")
        expect(p.locator("#message")).to_contain_text("明确写下")
        p.fill("#revision-input", "写清北京时间 <b>不要执行</b>")
        click(p, "submit-revision")
        expect(p.locator(".handoff h2")).to_contain_text("生成")
        text = p.locator("#step-text").text_content()
        assert "写清北京时间" in text and "私下核验单据标识" not in text
        hand(p, "生成", "北京时间上午九点")
        hand(p, "复核", REVIEW)
        expect(p.locator(".result-title")).to_contain_text("待检查")
        p.locator('[data-act="version"][data-id="2"]').click()
        expect(p.locator(".proof")).not_to_have_count(0)
        expect(p.locator(".answer")).to_contain_text("写清北京时间")
        expect(p.locator(".proof b")).to_have_count(0)
        assert_fits(p)
        click(p, "revise")
        expect(p.locator("#use-output")).to_be_checked()
        p.fill("#revision-input", "添加日期")
        click(p, "submit-revision")
        expect(p.locator("#instructions")).to_have_value(
            "通知客户会议时间\n\n请参考材料 revision-1.txt 中的旧版本，保留符合原要求的部分。本次修改要求\n添加日期"
        )
        expect(p.locator("#extension")).to_have_value("manual:")
        expect(p.locator("#file-list")).to_contain_text("revision-1.txt")
        click(p, "read-file")
        expect(p.locator("#sheet pre")).to_have_text("北京时间上午九点")
        p.keyboard.press("Escape")
        assert len(p.request.get(origin + "/api/runs", headers=HEADERS).json()) == 1
        assert not calls


def test_goal_order_and_comparison(tmp_path):
    def evaluate(_task, _data, output):
        return Assessment(score=json.loads(output)["m"])

    plugin = Extension("measure", "1", "指标", evaluate, metric="时长", direction="min")
    with session(tmp_path, [plugin]) as (p, calls, origin):
        p.fill("#instructions", "提交结果")
        p.select_option("#extension", "manual:measure@1")
        p.select_option("#format", "json")
        p.locator("#match summary").click()
        p.fill("#unordered_arrays", "/x")
        p.select_option("#format", "text")
        expect(p.locator("#format")).to_have_value("json")
        p.select_option("#strategy", "optimize")
        expect(p.locator("#goal-label")).to_have_text("时长 ≤")
        p.fill("#goal", "1e-1000")
        expect(p.locator("#goal")).to_have_attribute("aria-invalid", "true")
        p.fill("#goal", "4")
        p.select_option("#strategy", "first")
        expect(p.locator("#strategy")).to_have_value("optimize")
        p.select_option("#extension", "manual:")
        expect(p.locator("#goal-info")).to_contain_text("不匹配")
        click(p, "run")
        expect(p.locator("#sheet")).not_to_be_visible()
        p.select_option("#extension", "manual:measure@1")
        p.fill("#rounds", "2")
        click(p, "more")
        click(p, "more")
        click(p, "save")
        expect(p.locator("#save-state")).to_contain_text("已保存")
        click(p, "run")
        expect(p.locator("#sheet")).to_contain_text("时长 ≤ 4")
        click(p, "send")
        hand(p, "规划", "plan")
        for answer in ['{"x":[1,2],"m":6}', '{"m":6.0,"x":[2,1]}', '{"x":[1,2],"m":4}']:
            hand(p, "生成", answer)
            hand(p, "复核", REVIEW)
        expect(p.locator(".result-title")).to_contain_text("已完成")
        expect(p.locator(".finish-info")).to_contain_text("达到目标")
        expect(p.locator(".finish-info")).to_contain_text("2 个不同方案")
        expect(p.locator(".finish-info")).to_contain_text("少用 1 轮")
        p.locator('[data-act="version"][data-id="2"]').click()
        expect(p.locator(".lineage")).to_contain_text("与第 1 轮等价")
        p.locator("#raw-notes summary").click()
        expect(p.locator("#raw-notes")).to_contain_text("checked separately")
        click(p, "compare")
        p.select_option("#compare-a", "1")
        p.select_option("#compare-b", "2")
        expect(p.locator("#comparison")).to_contain_text("按任务规则等价")
        p.keyboard.press("Escape")
        p.set_viewport_size({"width": 360, "height": 760})
        assert_fits(p)
        click(p, "use-again")
        expect(p.locator("#extension")).to_have_value("manual:measure@1")
        expect(p.locator("#goal")).to_have_value("4")
        expect(p.locator("#unordered_arrays")).to_have_value("/x")
        assert_fits(p)
        click(p, "clear-goal")
        expect(p.locator("#goal")).to_have_value("")
        p.select_option("#strategy", "first")
        expect(p.locator("#goal-box")).not_to_be_visible()
        assert len(p.request.get(origin + "/api/runs", headers=HEADERS).json()) == 1
        assert not calls


def test_confirmed_roles_and_only_two_extra_requests(tmp_path):
    with session(tmp_path, replies=["plan", "x", REVIEW, "y", REVIEW]) as (p, calls, origin):
        cfg = {
            "base_url": "https://provider.example/v1",
            "model": "write",
            "key": "tmp",
            "planner_model": "plan",
            "reviewer_model": "review",
        }

        def setmodel(model):
            r = p.request.put(origin + "/api/settings", headers=HEADERS, data={**cfg, "model": model})
            assert r.ok

        setmodel("write")
        p.fill("#instructions", "work")
        p.check("#confirm_unverified")
        click(p, "run")
        click(p, "send")
        expect(p.locator(".result-title")).to_contain_text("待检查")
        setmodel("different")
        click(p, "revise")
        expect(p.locator("#sheet")).to_contain_text("请恢复原接口")
        expect(p.locator('[data-act="submit-revision"]')).to_have_count(0)
        p.keyboard.press("Escape")
        assert calls == ["plan", "write", "review"]
        setmodel("write")
        click(p, "revise")
        expect(p.locator("#sheet")).to_contain_text("2 次模型请求")
        expect(p.locator("#sheet")).to_contain_text("provider.example")
        p.fill("#revision-input", "change")
        p.evaluate("""() => {
            const b=document.querySelector('[data-act="submit-revision"]')
            b.click()
            b.click()
        }""")
        expect(p.locator('[data-act="version"]')).to_have_count(2)
        expect(p.locator(".result-title")).to_contain_text("待检查")
        assert calls == ["plan", "write", "review", "write", "review"]


def test_retry_after_lost_launch_ack(tmp_path):
    with session(tmp_path, replies=["ok"]) as (p, calls, origin):
        keys = []

        def lost(route):
            if route.request.method != "POST":
                route.continue_()
                return
            keys.append(route.request.headers["idempotency-key"])
            if len(keys) == 1:
                response = route.fetch()
                assert response.ok
                route.abort("connectionreset")
            else:
                route.continue_()

        p.route("**/api/runs", lost)
        cfg = {"base_url": "https://provider.example/v1", "model": "write", "key": "tmp"}
        assert p.request.put(origin + "/api/settings", headers=HEADERS, data=cfg).ok
        p.fill("#instructions", "work")
        p.click('[data-act="mode"][data-id="direct"]')
        click(p, "run")
        click(p, "send")
        expect(p.locator("#message")).to_contain_text("无法连接")
        click(p, "send")
        expect(p.locator(".result-title")).to_contain_text("已完成")
        assert len(keys) == 2 and keys[0] == keys[1]
        assert calls == ["write"]
        assert len(p.request.get(origin + "/api/runs", headers=HEADERS).json()) == 1


def test_revise_preserved_paths_and_length(tmp_path):
    with session(tmp_path, width=375) as (p, calls, origin):
        p.fill("#instructions", "准备通知")
        p.fill("#criteria", "文字清楚")
        p.check("#confirm_unverified")
        p.select_option("#format", "json")
        p.select_option("#extension", "manual:")
        click(p, "run")
        click(p, "send")
        hand(p, "规划", "plan")
        hand(p, "生成", '{"a/b~c":1,"internal":"<i>keep</i>","public":"三个字"}')
        hand(p, "复核", REVIEW)
        expect(p.locator(".result-title")).to_contain_text("待检查")
        click(p, "revise")
        p.fill("#revision-input", "只缩短 public")
        p.click("#revision-fields summary")
        p.check('[data-revision-preserve="/a~1b~0c"]')
        p.check('[data-revision-preserve="/internal"]')
        p.fill('[data-revision-max-chars="/public"]', "2")
        assert p.evaluate(
            'document.querySelector("#sheet").scrollWidth<=document.querySelector("#sheet").clientWidth+1'
        )
        click(p, "submit-revision")
        expect(p.locator(".handoff h2")).to_contain_text("生成")
        assert "/a~1b~0c" in p.locator("#step-text").text_content()
        hand(p, "生成", '{"a/b~c":true,"internal":"<i>keep</i>","public":"三个字"}')
        hand(p, "复核", REVIEW)
        expect(p.locator(".result-title")).to_contain_text("待检查")
        expect(p.locator('[data-act="version"][data-id="2"]')).to_have_attribute("aria-pressed", "true")
        expect(p.locator(".check-item.bad")).to_have_count(2)
        expect(p.locator(".inspector")).to_contain_text("本轮修订")
        uid = p.url.rsplit("/", 1)[-1]
        r = p.request.get(origin + "/api/runs/" + uid, headers=HEADERS).json()
        assert r["revisions"][0]["max_chars"] == {"/public": 2}
        assert r["revisions"][0]["preserve"] == ["/a~1b~0c", "/internal"]
        assert not r["versions"][-1]["passed"]
        assert not calls


def test_private_report_download(tmp_path):
    import re

    with session(tmp_path, width=365) as (p, calls, _origin):
        p.fill("#title", "文档校验</title><img src=x>")
        p.fill("#instructions", "private-task-body")
        p.fill("#criteria", "criterion-identifier")
        p.check("#confirm_unverified")
        p.select_option("#extension", "manual:")
        click(p, "run")
        click(p, "send")
        hand(p, "规划", "private-plan")
        output = "<script>alert(1)</script>document-content"
        hand(p, "生成", output)
        hand(
            p,
            "复核",
            json.dumps(
                {"verdicts": [True], "summary": "private-summary", "suggestion": "private-suggestion"}
            ),
        )
        expect(p.locator(".result-title")).to_contain_text("待检查")
        click(p, "decide")
        p.select_option("[data-judgment]", "yes")
        p.fill("#reason", "private-reason")
        click(p, "record-decision")
        expect(p.locator(".result-title")).to_contain_text("已完成")
        assert_fits(p)
        for details, source in [(False, False), (True, False), (False, True), (True, True)]:
            click(p, "receipt")
            expect(p.locator("#report-details")).not_to_be_checked()
            expect(p.locator("#report-output")).not_to_be_checked()
            if details:
                p.check("#report-details")
            if source:
                p.check("#report-output")
            with p.expect_download() as event:
                click(p, "download-receipt")
            target = tmp_path / f"report-{int(details)}-{int(source)}.html"
            event.value.save_as(target)
            html = target.read_text(encoding="utf8")
            assert "文档校验" in html and "private-" not in html
            assert ("criterion-identifier" in html) is details
            assert ("document-content" in html) is source
            assert "Content-Security-Policy" in html
            assert not re.search(r"(?i)<(script|form|iframe|img)\b", html)
            assert p.url.rsplit("/", 1)[-1] not in html
            doc = p.context.browser.new_page(locale="zh-CN", viewport={"width": 365, "height": 820})
            doc.route(
                "**/*",
                lambda route: (
                    route.continue_() if route.request.url.startswith("file://") else route.abort()
                ),
            )
            doc.goto(target.as_uri())
            assert_fits(doc)
            assert doc.locator("script,img,form,iframe,a").count() == 0
            doc.close()
        assert not calls
