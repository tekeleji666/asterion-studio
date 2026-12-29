"""Opt-in desktop and mobile browser test, isolated from user data and providers."""

import json
import os
import socket
import threading
import time
from contextlib import contextmanager

import httpx
import uvicorn
from playwright.sync_api import expect, sync_playwright

from asterion import Assessment, Extension, import_task
from asterion.app import create_app


@contextmanager
def server(workspace, calls, extensions=(), *, replies=None, external_executors=True):
    def respond(req):
        assert req.url.host == "provider.example"
        payload = json.loads(req.content)
        calls.append(payload["model"])
        text = next(answers)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": text}}], "usage": {"total_tokens": 5}}
        )

    def flag(ok):
        return json.dumps({"verdicts": [ok], "summary": "checked", "suggestion": "adjust"})

    answers = iter(
        replies if replies is not None else ["plan", "v1", flag(False), '{"value":"ok"}', flag(True)]
    )
    app = create_app(
        workspace,
        transport=httpx.MockTransport(respond),
        env={},
        extensions=extensions,
        external_executors=external_executors,
    )
    cfg = uvicorn.Config(app, host="127.0.0.1", log_level="error", proxy_headers=False)
    runner = uvicorn.Server(cfg)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        thread = threading.Thread(target=runner.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if runner.started:
                    break
                time.sleep(0.05)
            assert runner.started
            yield f"http://127.0.0.1:{port}"
        finally:
            runner.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive()


def test_browser(tmp_path):
    requests = []
    errors = []
    with server(tmp_path / "home", requests) as origin, sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("ASTERION_TEST_BROWSER") or None)
        try:
            page = browser.new_page(locale="zh-CN", viewport={"width": 1280, "height": 720})
            page.set_default_timeout(6000)

            def allow_local(route):
                if route.request.url.startswith((origin + "/", "blob:", "data:")):
                    route.continue_()
                else:
                    errors.append("Unexpected external browser request")
                    route.abort()

            page.route("**/*", allow_local)
            page.on("pageerror", lambda exc: errors.append(str(exc)))

            def action(key, within=""):
                page.locator(f'{within} [data-act="{key}"]').first.click()

            def fill(key, text):
                page.locator("#" + key).fill(text)

            page.goto(origin)
            expect(page.locator("#instructions")).to_be_visible()
            expect(page.locator(".run")).to_be_in_viewport()
            for name in ("runs", "notes", "tasks"):
                page.locator(f'nav a[href="#{name}"]').click()
                expect(page.locator(".empty")).to_be_visible()
            page.locator("#package-file").set_input_files(
                {"name": "test.md", "mimeType": "text/markdown", "buffer": b"# test\ntext"}
            )
            expect(page.locator("#instructions")).to_have_value("text")
            page.locator("#sources").set_input_files(
                {"name": "a.txt", "mimeType": "text/plain", "buffer": b"<b>x</b>"}
            )
            action("read-file")
            expect(page.locator("#sheet pre")).to_have_text("<b>x</b>")
            expect(page.locator("#sheet pre b")).to_have_count(0)
            page.keyboard.press("Escape")
            fill("criteria", "one")
            page.select_option("#format", "json")
            page.locator("#match summary").click()
            fill("json_keys", "value")
            fill("required", "ok")
            action("evaluate")
            fill("candidate", "{}")
            action("check-output")
            expect(page.locator("#evaluation h3")).to_contain_text("未满足")
            fill("candidate", '{"value":"ok"}')
            action("check-output")
            expect(page.locator("#evaluation h3")).to_contain_text("本机规则已通过")
            expect(page.locator("#evaluation .trial-missing")).to_contain_text("one")
            page.keyboard.press("Escape")
            action("save")
            expect(page.locator("#save-state")).to_contain_text("已保存")
            action("export")
            expect(page.locator("#include")).not_to_be_checked()
            with page.expect_download() as download:
                action("download-package")
            pkg = tmp_path / "task.zip"
            download.value.save_as(pkg)
            assert import_task("task.zip", pkg.read_bytes()).files == []
            action("config", "#mast")
            fill("address", "https://provider.example/v1")
            fill("model", "write")
            fill("secret", "test-only-input")
            page.locator(".roles summary").click()
            fill("planner", "plan")
            fill("reviewer", "review")
            action("save-settings")
            expect(page.locator("#sheet")).not_to_be_visible()
            action("run")
            expect(page.locator("#sheet")).to_contain_text("provider.example")
            assert not requests
            action("send")
            expect(page.locator(".result-title")).to_contain_text("已完成", timeout=12000)
            expect(page.locator("#answer")).to_have_text('{"value":"ok"}')
            assert requests == ["plan", "write", "review", "write", "review"]
            action("compare")
            expect(page.locator("#comparison tr.changed").first).to_be_visible()
            expect(page.locator("#comparison .pair-output pre")).to_have_count(2)
            page.keyboard.press("Escape")
            action("version")
            expect(page.locator("#answer")).to_have_text("v1")
            action("learn")
            action("save-note")
            expect(page.locator("#sheet")).not_to_be_visible()
            page.set_viewport_size({"width": 320, "height": 740})
            for name in ("runs", "notes", "tasks", "editor"):
                page.locator(f'nav a[href="#{name}"]').click()
                expect(page.locator(".item" if name != "editor" else "#instructions")).to_be_visible()
                assert page.evaluate("document.body.scrollWidth <= innerWidth")
            assert not errors
        finally:
            browser.close()


def test_no_api_paths(tmp_path):
    requests = []
    errors = []

    def solver(t, ctx, versions):
        return '{"n":0}' if not versions else '{"n":3}'

    def assessor(t, ctx, output):
        v = json.loads(output).get("n", 0)
        return Assessment(
            checks={"positive": v > 0},
            facts={"quantity": v > 0},
            score=v,
            evidence=f"n = {v}",
            patch=[{"op": "replace", "path": "/n", "value": 1}],
        )

    ext = Extension("test", "1", "test plugin", assessor, metric="count", solve=solver)
    with server(tmp_path / "home", requests, [ext]) as origin, sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("ASTERION_TEST_BROWSER") or None)
        try:
            page = browser.new_page(locale="zh-CN", viewport={"width": 1280, "height": 720})
            page.set_default_timeout(6500)
            page.on("pageerror", lambda exc: errors.append(str(exc)))

            def allow_local(route):
                if route.request.url.startswith((origin + "/", "blob:", "data:")):
                    route.continue_()
                else:
                    errors.append("Unexpected external browser request")
                    route.abort()

            page.route("**/*", allow_local)

            def action(key):
                page.locator(f'[data-act="{key}"]').first.click()

            def put(selector, name, text):
                page.locator("#" + selector).set_input_files(
                    {"name": name, "mimeType": "text/plain", "buffer": text.encode("utf8")}
                )

            page.goto(origin)
            action("show-roles")
            expect(page.locator(".role-list dt")).to_have_count(5)
            expect(page.locator("#sheet")).to_contain_text("test@1")
            page.keyboard.press("Escape")
            page.locator('nav a[href="#notes"]').click()
            expect(page.locator('[data-act="import-note"]')).to_be_visible()
            put("note-file", "SKILL.md", "---\nname: number\ndescription: info\n---\nbody")
            expect(page.locator("#note-title")).to_have_value("number")
            expect(page.locator("#note-text")).to_have_value("info\n\nbody")
            action("save-note")
            expect(page.locator(".item")).to_have_count(1)
            page.locator('nav a[href="#editor"]').click()
            page.fill("#instructions", "number")
            page.fill("#criteria", "quantity")
            action("pick-note")
            expect(page.locator(".match-terms")).to_contain_text("number")
            expect(page.locator(".file-chip")).to_have_count(0)
            action("reference")
            expect(page.locator(".file-chip")).to_have_count(1)
            page.select_option("#extension", "local:test@1")
            page.select_option("#format", "json")
            page.select_option("#strategy", "optimize")
            page.fill("#rounds", "2")  # Compare the two expected solver outputs.
            expect(page.locator("#budget")).to_contain_text("0 次")
            page.locator("#match summary").click()
            page.fill("#output_schema", '{"invalid"')
            action("save")
            expect(page.locator("#notice")).to_contain_text("JSON")
            page.fill(
                "#output_schema",
                '{"type":"object","required":["n"],"properties":{"n":{"type":"integer","minimum":1}}}',
            )
            page.select_option("#format", "text")
            expect(page.locator("#format")).to_have_value("json")
            action("evaluate")
            page.fill("#candidate", '{"n":0}')
            action("check-output")
            expect(page.locator("#evaluation")).to_contain_text("$.n")
            expect(page.locator("#evaluation")).to_contain_text("n = 0")
            page.keyboard.press("Escape")
            action("save")
            expect(page.locator("#save-state")).to_contain_text("已保存")
            action("preview")
            expect(page.locator("#sheet")).to_contain_text("test plugin")
            page.keyboard.press("Escape")
            action("run")
            action("send")
            expect(page.locator(".result-title")).to_contain_text("已完成", timeout=12000)
            expect(page.locator(".score")).to_have_text("3")
            expect(page.locator("#run-trace")).to_contain_text("求解器")
            action("version")
            page.locator("#repair summary").click()
            expect(page.locator("#repair")).to_contain_text("/n")
            expect(page.locator("#answer")).to_have_text('{"n":1}')
            action("compare")
            expect(page.locator("#comparison")).to_contain_text("count")
            expect(page.locator(".field-diff tbody th")).to_have_text("/n")
            expect(page.locator(".field-diff tbody td")).to_have_text(["1", "3"])
            page.locator(".text-diff summary").click()
            expect(page.locator(".text-diff del")).to_have_text("1")
            expect(page.locator(".text-diff ins")).to_have_text("3")
            page.select_option("#compare-b", "1")
            expect(page.locator("#comparison")).to_contain_text("请选择两个不同版本")
            page.select_option("#compare-a", "2")
            expect(page.locator(".text-diff del")).to_have_text("3")
            expect(page.locator(".text-diff ins")).to_have_text("1")
            page.keyboard.press("Escape")
            page.locator('nav a[href="#editor"]').click()
            page.select_option("#extension", "manual:test@1")
            page.select_option("#strategy", "first")
            action("run")
            action("send")
            expect(page.locator(".handoff h2")).to_contain_text("规划")
            page.reload()
            expect(page.locator("#step-text")).to_contain_text("plan_steps")
            action("share")
            action("issue-share")
            expect(page.locator("#share-text")).to_contain_text("asterion_join_run")
            page.keyboard.press("Escape")
            action("unshare")
            expect(page.locator('[data-act="unshare"]')).to_have_count(0)
            with page.expect_download() as download:
                action("export-step")
            assert download.value.suggested_filename == "plan-0.txt"
            page.fill("#reply", "{}")
            action("reply")
            expect(page.locator("#notice")).to_contain_text("规划")
            expect(page.locator("#reply")).to_have_value("{}")
            page.once("dialog", lambda d: d.accept())
            put("reply-file", "plan.txt", '{"plan_steps":["one"]}')
            expect(page.locator("#reply")).to_have_value('{"plan_steps":["one"]}')
            action("reply")
            expect(page.locator(".handoff h2")).to_contain_text("生成")
            page.fill("#reply", '{"n":4}')
            action("reply")
            expect(page.locator(".handoff h2")).to_contain_text("复核")
            expect(page.locator("#step-text")).to_contain_text("n = 4")
            page.set_viewport_size({"width": 320, "height": 700})
            assert page.evaluate("document.body.scrollWidth<=innerWidth")
            page.fill("#reply", '{"summary":"mistake","verdicts":[false],"suggestion":"wrong"}')
            action("reply")
            expect(page.locator(".result-title")).to_contain_text("已完成")
            expect(page.locator(".history .warning")).to_contain_text("复算")
            expect(page.locator(".history")).to_contain_text("mistake")
            assert page.evaluate("document.body.scrollWidth<=innerWidth")
            page.set_viewport_size({"width": 1280, "height": 720})
            action("use-again")
            page.select_option("#extension", "manual:")
            action("run")
            action("send")
            text = '{"n":4,"id":9876543210123456789,"safe":"<p>text</p>","ext":[null,true,{},[]]}'
            for expected, answer in [
                ("规划", "p"),
                ("生成", text),
                ("复核", '{"summary":"no","verdicts":[false],"suggestion":"check"}'),
                ("生成", text),
                ("复核", '{"summary":"yes","verdicts":[true],"suggestion":""}'),
            ]:
                expect(page.locator(".handoff h2")).to_contain_text(expected)
                page.fill("#reply", answer)
                action("reply")
            expect(page.locator(".result-title")).to_contain_text("待检查")
            expect(page.locator("#answer .json-view")).to_contain_text("9876543210123456789")
            expect(page.locator("#answer p")).to_have_count(0)
            action("toggle-output")
            assert page.locator("#answer").text_content() == text
            expect(page.locator(".version-row")).not_to_contain_text("推荐")
            action("compare")
            expect(page.locator(".diff-note")).to_contain_text("两轮成品逐字相同")
            expect(page.locator(".diff-note")).to_contain_text("第 1 项原始复核结论不同")
            expect(page.locator("#comparison")).to_contain_text("原始复核意见")
            expect(page.locator("#comparison")).to_contain_text("采纳的结论")
            page.keyboard.press("Escape")
            action("decide")
            action("record-decision")
            expect(page.locator("#message")).to_contain_text("裁定依据")
            page.select_option("[data-judgment]", "yes")
            page.fill("#reason", "checked inputs")
            action("record-decision")
            expect(page.locator(".result-title")).to_contain_text("已完成")
            expect(page.locator(".history")).to_contain_text("checked inputs")
            expect(page.locator(".version-row")).to_contain_text("推荐")
            action("learn")
            assert "checked inputs" not in page.locator("#note-text").input_value()
            page.click("#append-evidence")
            assert "checked inputs" in page.locator("#note-text").input_value()
            page.click("#append-result")
            assert text in page.locator("#note-text").input_value()
            page.once("dialog", lambda d: d.accept())
            page.keyboard.press("Escape")
            assert not requests and not errors
        finally:
            browser.close()


def test_compare_browser(tmp_path):
    """Diff the source, preserve Unicode, escape user text and bound large rewrites."""
    requests = []
    with server(tmp_path / "home", requests) as origin, sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("ASTERION_TEST_BROWSER") or None)
        try:
            page = browser.new_page(locale="zh-CN", viewport={"width": 345, "height": 760})
            page.goto(origin)
            result = page.evaluate(
                r"""async () => {
                  const {changes, compareText} = await import("/assets/changes.js")
                  function render(a,b) {
                    const root = document.createElement("main")
                    root.innerHTML = changes({output:a}, {output:b})
                    return root
                  }
                  const diff = render("文字☀甲","文字☀🌀")
                  const html = render("<b>旧版</b>", "<u>新版</u>")
                  const raw = render('{"a":9876543210123456789}', '{"a":9876543210123456780}')
                  const space = render('one two', 'one\ntwo')
                  const p = "甲乙丙丁\n".repeat(3600)
                  const large = compareText(p+"A\n", p+"B\n")
                  const huge = render("a".repeat(120000), "b".repeat(120000))
                  return [
                     diff.querySelector("ins").textContent, diff.querySelector("del").textContent,
                     diff.querySelector(".added").textContent, html.querySelectorAll("u,b").length,
                     raw.querySelector("ins").textContent,
                     space.querySelector("ins").textContent.trim(),
                     large.unit, large.chunks.filter(p=>p.removed).map(p=>p.value).join(""),
                     huge.textContent.includes("超出快速对比范围"),
                     render(p+"同",p+"同").textContent.includes("逐字相同"),
                     render("甲".repeat(400)+"旧","甲".repeat(400)+"新").textContent.includes("省略")
                  ]
                }"""
            )
            assert result == ["🌀", "甲", "新增 1 字符", 0, "0", "↵", "行", "A\n", True, True, True]
            fields = page.evaluate(
                r"""async () => {
                  const {fieldChanges} = await import("/assets/changes.js")
                  const v = output=>({output,checks:[{}, {ok:true}],round:1})
                  function render(a,b){
                    const root=document.createElement("main")
                    root.innerHTML = fieldChanges(v(a),v(b))
                    return root
                  }
                  const changed = render(
                    '{"a/~": [123456789012345678901,"<b>"], "m":null}',
                    '{"a/~": [123456789012345678902,"<s>"], "new":false}'
                  )
                  const reorder=render('{"one":2,"two":[]}', '{ "two": [], "one": 2 }')
                  const many=render("[]",JSON.stringify(Array(28).fill("x")))
                  const deep="[".repeat(35)+"0"+"]".repeat(35)
                  return [
                    [...changed.querySelectorAll("tbody th")].map(n=>n.textContent),
                    [...changed.querySelectorAll("tbody td")].map(n=>n.textContent),
                    changed.querySelectorAll("b,s").length,
                    reorder.textContent.includes("字段值相同"),
                    many.querySelectorAll("tbody tr").length,
                    many.textContent.includes("28 处"),
                    render(deep,'[]').textContent
                  ]
                }"""
            )
            assert fields == [
                ["/a~1~0/0", "/a~1~0/1", "/m", "/new"],
                [
                    "123456789012345678901",
                    "123456789012345678902",
                    '"<b>"',
                    '"<s>"',
                    "null",
                    "无此项",
                    "无此项",
                    "false",
                ],
                0,
                True,
                24,
                True,
                "",
            ]
            assert not requests
        finally:
            browser.close()


def test_data_rule_editor_and_human_signoff(tmp_path):
    calls, errors = [], []
    with server(tmp_path / "home", calls) as origin, sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("ASTERION_TEST_BROWSER") or None)
        try:
            p = browser.new_page(locale="zh-CN", viewport={"width": 1280, "height": 780})
            p.set_default_timeout(6000)
            p.on("pageerror", lambda e: errors.append(str(e)))

            def guard(route):
                if route.request.url.startswith((origin + "/", "data:", "blob:")):
                    route.continue_()
                else:
                    errors.append(route.request.url)
                    route.abort()

            p.route("**/*", guard)

            def button(name):
                p.locator('[data-act="' + name + '"]').first.click()

            def item(text):
                return {"name": "s.csv", "buffer": text.encode(), "mimeType": "text/csv"}

            p.goto(origin + "/#editor")
            p.fill("#instructions", "x")
            p.fill("#criteria", "amount\nstyle")
            p.check("#confirm_unverified")
            button("new-rule")
            p.set_input_files("#rule-pick", item("kind,n\nA,0.1\nB,9\nA,0.2"))
            p.select_option("#rule-column", "n")
            p.select_option("#rule-where", "kind")
            p.fill("#rule-filter", "A")
            p.fill("#rule-target", "n")
            p.select_option("#rule-criterion", "amount")
            expect(p.locator("#rule-preview")).to_contain_text("0.3")
            expect(p.locator("#rule-preview")).to_contain_text("2/3")
            p.fill("#rule-filter", "X")
            expect(p.locator("#rule-apply")).to_be_disabled()
            expect(p.locator("#rule-preview")).to_contain_text("没有符合")
            p.fill("#rule-filter", "A")
            expect(p.locator("#rule-apply")).to_be_enabled()
            for width in [320, 390, 1280]:
                p.set_viewport_size({"width": width, "height": 760})
                assert p.evaluate(
                    "document.querySelector('.dialog-main').scrollWidth<=document.querySelector('.dialog-main').clientWidth"
                )
            p.click("#rule-apply")
            expect(p.locator("#format")).to_have_value("json")
            p.select_option("#format", "markdown")
            expect(p.locator("#format")).to_have_value("json")
            expect(p.locator("#data-rules")).to_contain_text("/n")
            p.fill("#criteria", "changed\nstyle")
            expect(p.locator("#data-rules")).to_contain_text("重新绑定")
            button("edit-rule")
            p.select_option("#rule-criterion", "changed")
            p.click("#rule-apply")
            p.select_option("#extension", "manual:")
            button("save")
            expect(p.locator("#save-state")).to_contain_text("已保存")
            button("export")
            with p.expect_download() as download:
                button("download-package")
            stub = import_task("x.zip", download.value.path().read_bytes())
            assert (
                stub.confirm_unverified and not stub.files and stub.data_rules[0].criterion == "changed"
            )
            button("remove-file")
            expect(p.locator("#data-rules")).to_contain_text("缺少同名材料")
            p.set_input_files("#sources", item("kind,v\nA,1\nB,9\nA,2"))
            button("edit-rule")
            expect(p.locator("#rule-preview")).to_contain_text("找不到列")
            p.select_option("#rule-column", "v")
            expect(p.locator("#rule-preview")).to_contain_text("应为 3")
            p.click("#rule-apply")
            button("evaluate")
            p.fill("#candidate", '{"n":4}')
            button("check-output")
            expect(p.locator("#evaluation .data-proof tbody td").nth(0)).to_have_text("3")
            expect(p.locator("#evaluation .data-proof tbody td").nth(1)).to_have_text("4")
            expect(p.locator("#evaluation .trial-missing")).to_contain_text("style")
            p.click("#preview-correction")
            expect(p.locator("#correction-preview pre")).to_have_text('{"n":3}')
            expect(p.locator("#candidate")).to_have_value('{"n":4}')
            p.click("#cancel-correction")
            expect(p.locator("#candidate")).to_have_value('{"n":4}')
            p.click("#preview-correction")
            p.click("#apply-correction")
            expect(p.locator("#candidate")).to_have_value('{"n":3}')
            expect(p.locator("#evaluation .trial-missing")).to_contain_text("style")
            with p.expect_download() as corrected:
                p.click("#download-trial")
            assert corrected.value.path().read_text(encoding="utf8") == '{"n":3}'
            p.click("#undo-correction")
            expect(p.locator("#candidate")).to_have_value('{"n":4}')
            p.click("#preview-correction")
            p.fill("#candidate", '{"n":5}')
            expect(p.locator("#apply-correction")).to_have_count(0)
            p.keyboard.press("Escape")
            button("run")
            expect(p.locator("#sheet")).to_contain_text("逐条确认")
            button("send")
            for phase, ans in [
                ("规划", "p"),
                ("生成", '{"n":3}'),
                ("复核", '{"verdicts":[false,true],"summary":"opinion","suggestion":"discard"}'),
            ]:
                expect(p.locator(".handoff h2")).to_contain_text(phase)
                p.fill("#reply", ans)
                button("reply")
            expect(p.locator(".result-title")).to_contain_text("待检查")
            expect(p.locator(".proof .suggestion")).to_contain_text("discard")
            expect(p.locator(".data-proof")).to_contain_text("1 / 1 项通过")
            expect(p.locator(".inspector")).to_contain_text("等你确认")
            button("decide")
            expect(p.locator("[data-judgment]")).to_have_count(1)
            p.select_option("[data-judgment]", "yes")
            p.fill("#reason", "checked")
            button("record-decision")
            expect(p.locator(".result-title")).to_contain_text("已完成")
            button("learn")
            assert "checked" not in p.input_value("#note-text")
            p.click("#append-evidence")
            p.once("dialog", lambda d: d.accept())
            assert "discard" not in p.input_value("#note-text") and "checked" in p.input_value(
                "#note-text"
            )
            p.keyboard.press("Escape")
            p.locator('nav a[href="#editor"]').click()
            button("new")
            button("replace")
            p.fill("#instructions", "one")
            p.set_input_files(
                "#sources",
                {"name": "a.json", "mimeType": "application/json", "buffer": b'{"n":"<u>","count":2}'},
            )
            expect(p.locator("#file-list")).to_contain_text("a.json")
            button("new-rule")
            p.fill("#rule-copy", "n")
            p.fill("#rule-target", "/n")
            expect(p.locator("#rule-preview")).to_contain_text('"<u>"')
            expect(p.locator("#rule-preview u")).to_have_count(0)
            p.click("#rule-apply")
            assert "/n" in p.input_value("#criteria")
            button("edit-rule")
            p.fill("#rule-target", "/r/n")
            p.click("#rule-apply")
            assert (
                p.input_value("#criteria").startswith("/r/n ")
                and len(p.input_value("#criteria").splitlines()) == 1
            )
            assert not errors and not calls
        finally:
            browser.close()


def test_live_handoff_recovers_after_poll_error_and_preserves_drafts(tmp_path):
    calls, errors = [], []
    with server(tmp_path / "home", calls) as origin, sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("ASTERION_TEST_BROWSER") or None)
        try:
            page = browser.new_page(locale="zh-CN")
            page.set_default_timeout(10000)
            page.on("pageerror", lambda e: errors.append(str(e)))
            headers = {"X-Asterion": "1", "X-Engine": "manual"}
            record = page.request.post(
                origin + "/api/runs",
                headers=headers,
                data={"instructions": "local smoke", "criteria": ["criterion"], "rounds": 1},
            )
            assert record.ok
            uid = record.json()["id"]
            uri = origin + "/api/runs/" + uid
            reads = []

            def guard(route):
                if route.request.url == uri and route.request.method == "GET":
                    reads.append(1)
                    if len(reads) == 2:
                        route.fulfill(status=503, json={"detail": "temporary"})
                        return
                if route.request.url.startswith((origin + "/", "data:", "blob:")):
                    route.continue_()
                else:
                    errors.append(route.request.url)
                    route.abort()

            page.route("**/*", guard)
            page.goto(origin + "/#runs/" + uid)
            expect(page.locator("#reply")).to_be_visible()
            area = page.locator("#reply")
            area.fill("draft from this tab")
            area.evaluate("(el) => el.setSelectionRange(5, 9)")
            assert area.evaluate("(el) => document.activeElement === el")
            assert (
                page.evaluate("window.dispatchEvent(new Event('beforeunload',{cancelable:true}))")
                is False
            )
            page.once("dialog", lambda d: d.dismiss())
            page.set_input_files(
                "#reply-file",
                {"name": "other.txt", "mimeType": "text/plain", "buffer": b"other text"},
            )
            expect(area).to_have_value("draft from this tab")

            read = page.request.get(uri, headers=headers)
            assert read.ok
            step = read.json()["handoff"]
            share = page.request.post(uri + "/share", headers=headers)
            assert share.ok
            expect(page.locator('[data-act="unshare"]')).to_be_visible(timeout=12000)
            expect(area).to_have_value("draft from this tab")
            assert area.evaluate(
                "(el) => document.activeElement === el && el.selectionStart === 5 && el.selectionEnd === 9"
            )
            assert len(reads) >= 3

            result = page.request.post(
                uri + "/reply", headers=headers, data={"step_id": step["id"], "answer": "plan"}
            )
            assert result.ok
            expect(page.locator(".handoff h2")).to_contain_text("生成", timeout=12000)
            expect(page.locator("#reply")).to_have_value("")
            expect(page.locator('[data-act="download-draft"]')).to_be_visible()
            with page.expect_download() as saved:
                page.locator('[data-act="download-draft"]').click()
            assert saved.value.path().read_text(encoding="utf8") == "draft from this tab"
            page.locator('[data-act="discard-draft"]').click()
            expect(page.locator('[data-act="download-draft"]')).to_have_count(0)
            assert (
                page.evaluate("window.dispatchEvent(new Event('beforeunload',{cancelable:true}))")
                is True
            )

            page.locator('nav a[href="#runs"]').click()
            expect(page.locator(".item .status")).to_have_text("等待答复")
            step = page.request.get(uri, headers=headers).json()["handoff"]
            assert page.request.post(
                uri + "/reply", headers=headers, data={"step_id": step["id"], "answer": "answer"}
            ).ok
            # List polling must include waiting records even when the only active run is manual.
            expect(page.locator(".item .status")).to_have_text("等待答复")
            step = None
            for _ in range(40):
                r = page.request.get(uri, headers=headers).json()
                if r.get("handoff", {}).get("phase") == "review":
                    step = r["handoff"]
                    break
                time.sleep(0.05)
            assert step
            assert page.request.post(
                uri + "/reply",
                headers=headers,
                data={
                    "step_id": step["id"],
                    "answer": '{"verdicts":[true],"summary":"ok","suggestion":""}',
                },
            ).ok
            expect(page.locator(".item .status")).to_have_text("已完成", timeout=12000)
            assert not calls and not errors
        finally:
            browser.close()


def test_note_save_preserves_edits_made_during_request(tmp_path):
    calls, errors = [], []
    with server(tmp_path / "home", calls) as origin, sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("ASTERION_TEST_BROWSER") or None)
        try:
            page = browser.new_page(locale="zh-CN")
            page.set_default_timeout(6000)
            page.on("pageerror", lambda e: errors.append(str(e)))
            held = []

            def guard(route):
                if (
                    route.request.url == origin + "/api/library/notes"
                    and route.request.method == "POST"
                ):
                    held.append(route)
                elif route.request.url.startswith((origin + "/", "data:", "blob:")):
                    route.continue_()
                else:
                    errors.append(route.request.url)
                    route.abort()

            page.route("**/*", guard)
            page.goto(origin + "/#notes")
            page.locator('[data-act="new-note"]').click()
            page.fill("#note-title", "note")
            page.fill("#note-text", "initial")
            page.locator('[data-act="save-note"]').click()
            expect(page.locator('[data-act="save-note"]')).to_have_attribute("aria-busy", "true")
            page.wait_for_timeout(150)
            assert len(held) == 1
            page.fill("#note-text", "edited while saving")
            page.keyboard.press("Escape")
            expect(page.locator("#note-text")).to_have_value("edited while saving")
            held[0].continue_()
            expect(page.locator('[data-act="save-note"]')).to_be_enabled()
            expect(page.locator("#note-text")).to_have_value("edited while saving")
            page.locator('[data-act="save-note"]').click()
            expect(page.locator("#sheet")).not_to_be_visible()
            expect(page.locator(".item")).to_have_count(1)
            page.locator('[data-act="edit-note"]').click()
            expect(page.locator("#note-text")).to_have_value("edited while saving")
            assert not calls and not errors
        finally:
            browser.close()


def test_run_list_ignores_delayed_previous_visit(tmp_path):
    calls, errors = [], []
    with server(tmp_path / "home", calls) as origin, sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("ASTERION_TEST_BROWSER") or None)
        try:
            page = browser.new_page(locale="zh-CN")
            page.set_default_timeout(6000)
            page.on("pageerror", lambda e: errors.append(str(e)))
            held = []

            def guard(route):
                if route.request.url == origin + "/api/runs" and not held:
                    held.append(route)
                elif route.request.url.startswith((origin + "/", "data:", "blob:")):
                    route.continue_()
                else:
                    errors.append(route.request.url)
                    route.abort()

            page.route("**/*", guard)
            page.goto(origin + "/#runs")
            expect(page.locator(".wait")).to_be_visible()
            page.wait_for_timeout(150)
            assert len(held) == 1
            page.locator('nav a[href="#editor"]').click()
            expect(page.locator("#instructions")).to_be_visible()
            assert page.request.post(
                origin + "/api/runs",
                headers={"X-Asterion": "1", "X-Engine": "manual"},
                data={"instructions": "new visit smoke"},
            ).ok
            page.locator('nav a[href="#runs"]').click()
            expect(page.locator(".item")).to_contain_text("new visit smoke")
            held[0].fulfill(status=200, json=[])
            page.wait_for_timeout(150)
            expect(page.locator(".item")).to_contain_text("new visit smoke")
            assert not errors and not calls
        finally:
            browser.close()
