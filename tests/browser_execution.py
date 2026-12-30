"""Run the production UI with an isolated provider, no private inputs."""

import json
import os
import re
from zipfile import ZipFile

import pytest
from browser_api import configure, workspace
from browser_iteration import assert_fits, click
from playwright.sync_api import expect


def test_modes_budget_and_mobile(tmp_path):
    with workspace(tmp_path / "home") as (p, calls, _url):
        p.fill("#instructions", "Fit a classifier.")
        p.set_input_files(
            "#sources",
            {"name": "rows.csv", "mimeType": "text/csv", "buffer": b"f,y\n" + b"1,1\n0,0\n" * 10},
        )
        expect(p.locator("#file-list")).to_contain_text("rows.csv")
        click(p, "execution")
        for w in (1280, 390, 320, 768):
            p.set_viewport_size({"width": w, "height": 820})
            for mode in ("plain", "tools", "python", "ml"):
                p.click(f'[data-kind="{mode}"]')
                assert_fits(p)
                assert p.locator("#sheet").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
        p.select_option("#x-target", "y")
        p.select_option("#x-metric", "auc")
        p.fill("#x-repairs", "1")
        click(p, "apply-execution")
        expect(p.locator("#execution-kind")).to_contain_text("机器学习")
        expect(p.locator("#format")).to_be_disabled()
        expect(p.locator("#goal-label")).to_contain_text("auc")
        expect(p.locator("#budget")).to_contain_text("57 次")
        p.fill("#goal", "0.84")
        click(p, "preview")
        expect(p.locator(".execution-scope")).to_contain_text("验证 4 行")
        expect(p.locator(".request")).not_to_contain_text("f,y")
        assert not calls


@pytest.mark.skipif(
    os.getenv("ASTERION_TEST_ISOLATION") != "1", reason="requires WSL2 or Linux user namespaces"
)
def test_staged_python_through_browser(tmp_path):
    answers = [
        json.dumps({"code": code})
        for code in ("print(6*7)", "print(not_defined)", "print(int(open('previous.txt').read())+1)")
    ]
    with workspace(tmp_path / "home", replies=answers) as (p, calls, _origin):
        p.fill("#instructions", "Compute the requested number.")
        click(p, "run")
        configure(p)
        p.click('[data-act="mode"][data-id="direct"]')
        click(p, "execution")
        p.click('[data-kind="python"]')
        p.fill("#x-stages", "calculate, result")
        p.fill("#x-repairs", "1")
        click(p, "check-runtime")
        expect(p.locator("#runtime-status")).to_contain_text("检查通过", timeout=20000)
        click(p, "apply-execution")
        expect(p.locator("#budget")).to_contain_text("4 次")
        click(p, "run")
        expect(p.locator(".execution-scope")).to_contain_text("隔离 Python")
        assert not calls
        click(p, "send")
        expect(p.locator(".result-title")).to_contain_text("已完成", timeout=40000)
        expect(p.locator("#answer")).to_have_text("43")
        expect(p.locator(".exec-artifacts")).to_contain_text("修复 1 次")
        expect(p.locator("#execution-log")).to_contain_text("NameError")
        assert calls == ["writer"] * 3
        with p.expect_download() as d:
            click(p, "archive")
        with ZipFile(d.value.path()) as z:
            assert z.read("result.md") == b"43"
            assert b"previous.txt" in z.read("source/result.py")
        for w in (390, 320, 1280):
            p.set_viewport_size({"width": w, "height": 800})
            assert_fits(p)
        click(p, "receipt")
        with p.expect_download() as report:
            click(p, "download-receipt")
        html = report.value.path().read_text(encoding="utf8")
        assert "执行概况" in html and "修复次数" in html and "第 2 阶段" in html
        assert "previous.txt" not in html and "NameError" not in html
        click(p, "revise")
        expect(p.locator("#prior-summary")).to_have_value(
            "第 1 轮 · 通过验收\ncalculate → result（修复 1 次）"
        )
        p.fill("#revision-input", "Check another value")
        p.check("#prior-sources")
        click(p, "submit-revision")
        if p.locator('[data-act="replace"]').is_visible():
            click(p, "replace")
        expect(p.locator("#instructions")).to_have_value(re.compile(".*Check another value", re.DOTALL))
        assert "previous.txt" in p.input_value("#instructions")
        assert calls == ["writer"] * 3
