"""Run ECO and a synthetic provider over real loopback HTTP, then exercise the UI."""
import asyncio
import json
import os
import shutil
import socket
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from playwright.sync_api import expect, sync_playwright

from eco.api import create_app


@contextmanager
def serve(app):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        running = uvicorn.Server(uvicorn.Config(app, log_level="error", proxy_headers=False))
        thread = threading.Thread(target=running.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 8
            while not running.started and time.monotonic() < deadline:
                time.sleep(0.05)
            assert running.started, "Server startup timed out"
            yield f"http://127.0.0.1:{port}"
        finally:
            running.should_exit = True
            thread.join(timeout=8)
            assert not thread.is_alive(), "Server failed to shut down"


def mock_provider():
    app = FastAPI()
    attempts = {}
    cancelled = threading.Event()

    @app.post("/v1/chat/completions")
    async def reply(request: Request):
        payload = await request.json()
        text = payload["messages"][-1]["content"]
        if not payload["stream"]:
            return {"choices": [{"message": {"content": "OK"}}]}
        attempts[text] = attempts.get(text, 0) + 1
        if "服务异常" in text and attempts[text] == 1:
            return JSONResponse({"error": "synthetic failure"}, 429)

        async def stream():
            try:
                if payload.get("tools"):
                    if "测试撤销" in text:
                        title = "测试撤销权限"
                    else:
                        title = "审阅下周计划" if "下周" in text else "回顾阅读进度"
                    call = {"index": 0, "type": "function", "function": {
                        "name": "create_local_task", "arguments": json.dumps({
                            "title": title, "notes": "检查已完成的事项", "due_on": "2035-03-04",
                        }),
                    }}
                    frame = {"choices": [{"delta": {"tool_calls": [call]}, "finish_reason": "tool_calls"}]}
                    yield "data: " + json.dumps(frame) + "\n\n"
                    yield "data: [DONE]\n\n"
                    return
                chunks = ["我先帮你把计划分成三步。", "\n\n1. 列出今天最重要的事。\n2. 留一段弹性时间。\n3. 晚些回顾进度。"]
                for index, chunk in enumerate(chunks):
                    content = {"choices": [{"delta": {"content": chunk}}]}
                    yield "data: " + json.dumps(content) + "\n\n"
                    if index == 0:
                        await asyncio.sleep(8 if "长回答" in text and attempts[text] == 1 else 0.45)
                yield 'data: {"choices":[],"usage":{"prompt_tokens":96,"completion_tokens":48}}\n\n'
                yield "data: [DONE]\n\n"
            except asyncio.CancelledError:
                cancelled.set()
                raise
        return StreamingResponse(stream(), media_type="text/event-stream")

    return app, cancelled


def test_browser(browser, origin, provider_url, cancelled, artifacts):
    context = browser.new_context(viewport={"width": 1400, "height": 920}, timezone_id="UTC")
    page = context.new_page()
    page.add_init_script(SYNTHETIC_READING + SYNTHETIC_DICTATION + 'dictationTest.availability["zh-CN"] = "available";')
    page.add_init_script("""
        window.notificationTest = {permissionRequests:0, notifications:[]};
        window.Notification = class {
          static permission = "default";
          static requestPermission() {
            window.notificationTest.permissionRequests += 1;
            this.permission = "granted";
            return Promise.resolve(this.permission);
          }
          constructor(title, options) {
            this.title = title;
            this.options = options;
            window.notificationTest.notifications.push({title, body:options.body, tag:options.tag});
          }
          close() {}
        };
    """)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("dialog", lambda dialog: dialog.accept())
    page.goto(origin, wait_until="networkidle")
    expect(page.locator("#service-status")).to_have_text("本地服务在线")
    expect(page.locator("#send")).to_be_disabled()
    page.screenshot(path=artifacts / "eco-alpha-desktop.png")

    avatar_preview = page.get_by_role("button", name="预览全息形象")
    avatar_preview.click()
    stage = page.get_by_role("region", name="本机连续语音")
    expect(stage.get_by_role("status")).to_contain_text("配置并授权聊天模型后")
    expect(stage.get_by_role("button", name="开始语音对话")).to_be_hidden()
    expect(stage.locator("canvas")).to_be_in_viewport()
    assert page.evaluate("dictationTest.checks.length + dictationTest.sessions.length") == 0
    stage.get_by_role("button", name="配置聊天模型").click()
    expect(page.get_by_role("dialog", name="模型配置")).to_be_visible()
    page.get_by_role("button", name="取消", exact=True).click()
    expect(stage).to_be_visible()
    stage.get_by_role("button", name="返回文字对话").click()
    expect(avatar_preview).to_be_focused()

    page.locator("#navigation [data-view=tasks]").click()
    page.get_by_role("button", name="新建待办").click()
    task_dialog = page.get_by_role("dialog", name="新建待办")
    task_dialog.get_by_label("标题").fill("整理阅读笔记")
    task_dialog.get_by_label("截止日期").fill("2032-09-24")
    task_dialog.get_by_label("提醒时间").fill("2000-01-01T10:00")
    task_dialog.get_by_label("备注").fill("把本周的阅读摘录放在一起。")
    task_dialog.get_by_role("button", name="保存待办").click()
    open_tasks = page.locator("#open-tasks")
    completed_tasks = page.locator("#completed-tasks")
    expect(open_tasks).to_contain_text("2032-09-24")
    reminder_panel = page.locator("#task-reminder-panel")
    expect(reminder_panel).to_contain_text("整理阅读笔记")
    assert page.evaluate("notificationTest.permissionRequests") == 0
    page.get_by_role("button", name="启用系统通知").click()
    expect(page.get_by_role("status").filter(has_text="已授权")).to_be_visible()
    page.evaluate("Object.defineProperty(document, 'hidden', {value:true, configurable:true})")
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline and not page.evaluate(
        "notificationTest.notifications.some(item => item.body === '整理阅读笔记')"
    ):
        page.wait_for_timeout(50)
    assert page.evaluate("notificationTest.notifications.filter(item => item.body === '整理阅读笔记').length") == 1
    page.wait_for_timeout(250)
    assert page.evaluate("notificationTest.notifications.filter(item => item.body === '整理阅读笔记').length") == 1
    page.evaluate("delete document.hidden; document.dispatchEvent(new Event('visibilitychange'))")
    reminder_toggle = page.get_by_label("启用本机待办提醒")
    reminder_toggle.uncheck()
    expect(reminder_panel).to_be_hidden()
    reminder_toggle.check()
    expect(reminder_panel).to_contain_text("整理阅读笔记")
    quiet_form = page.locator("#quiet-hours")
    page.evaluate("""() => {
      const NativeDate = window.Date;
      const fixed = NativeDate.parse("2026-11-30T23:30:00Z");
      window.Date = class extends NativeDate {
        constructor(...args) { super(...(args.length ? args : [fixed])); }
        static now() { return fixed; }
      };
    }""")
    quiet_form.get_by_label("启用免打扰").check()
    quiet_form.get_by_label("开始时间").fill("22:00")
    quiet_form.get_by_label("结束时间").fill("07:00")
    quiet_form.get_by_role("button", name="保存免打扰设置").click()
    expect(reminder_panel).to_contain_text("免打扰中")
    expect(reminder_panel).not_to_contain_text("整理阅读笔记")
    quiet_form.get_by_label("开始时间").fill("07:00")
    quiet_form.get_by_label("结束时间").fill("07:00")
    quiet_form.get_by_role("button", name="保存免打扰设置").click()
    expect(reminder_panel).to_contain_text("免打扰中")
    quiet_form.get_by_label("启用免打扰").uncheck()
    quiet_form.get_by_role("button", name="保存免打扰设置").click()
    expect(reminder_panel).to_contain_text("整理阅读笔记")
    reminder_panel.get_by_role("button", name="已查看").click()
    expect(reminder_panel).to_be_hidden()
    open_tasks.get_by_role("button", name="编辑").click()
    task_dialog = page.get_by_role("dialog", name="编辑待办")
    task_dialog.get_by_label("标题").fill("整理本周阅读笔记")
    task_dialog.get_by_label("提醒时间").fill("2001-01-01T10:00")
    task_dialog.get_by_role("button", name="保存待办").click()
    expect(open_tasks).to_contain_text("整理本周阅读笔记")
    expect(reminder_panel).to_contain_text("整理本周阅读笔记")
    reminder_panel.get_by_role("button", name="已查看").click()
    open_tasks.get_by_role("button", name="标为完成").click()
    expect(completed_tasks).to_contain_text("整理本周阅读笔记")
    expect(reminder_panel).to_be_hidden()
    page.reload(wait_until="networkidle")
    page.locator("#navigation [data-view=tasks]").click()
    expect(completed_tasks).to_contain_text("整理本周阅读笔记")
    completed_tasks.get_by_role("button", name="重开").click()
    expect(open_tasks).to_contain_text("整理本周阅读笔记")
    expect(reminder_panel).to_contain_text("整理本周阅读笔记")
    reminder_panel.get_by_role("button", name="已查看").click()
    expect(reminder_panel).to_be_hidden()
    page.screenshot(path=artifacts / "eco-alpha-tasks.png")
    open_tasks.get_by_role("button", name="删除").click()
    expect(open_tasks).to_contain_text("没有待完成的事项")

    page.get_by_role("button", name="新建待办").click()
    recurring_dialog = page.get_by_role("dialog", name="新建待办")
    recurring_dialog.get_by_label("标题").fill("每周整理学习笔记")
    recurring_dialog.get_by_label("提醒频率").select_option("weekly")
    expect(recurring_dialog.get_by_label("提醒时间")).to_have_attribute("required", "")
    recurring_dialog.get_by_label("提醒时间").fill("2001-01-01T10:05")
    recurring_dialog.get_by_role("button", name="保存待办").click()
    recurring_card = open_tasks.locator("article").filter(has_text="每周整理学习笔记")
    expect(recurring_card).to_contain_text("每周提醒 · UTC")
    expect(recurring_card).to_contain_text("下次提醒")
    expect(reminder_panel).to_contain_text("每周整理学习笔记")
    recurring_card.scroll_into_view_if_needed()
    page.screenshot(path=artifacts / "eco-recurring-reminders.png")
    recurring_card.get_by_role("button", name="暂停提醒").click()
    expect(recurring_card).to_contain_text("已暂停")
    expect(reminder_panel).to_be_hidden()
    page.reload(wait_until="networkidle")
    page.locator("#navigation [data-view=tasks]").click()
    expect(recurring_card).to_contain_text("已暂停")
    recurring_card.get_by_role("button", name="恢复提醒").click()
    expect(reminder_panel).to_contain_text("每周整理学习笔记")
    reminder_panel.get_by_role("button", name="已查看").click()
    expect(reminder_panel).to_be_hidden()
    recurring_card.get_by_role("button", name="取消提醒").click()
    expect(recurring_card).not_to_contain_text("每周提醒")
    expect(recurring_card).to_contain_text("每周整理学习笔记")
    expect(recurring_card.get_by_role("button", name="取消提醒")).to_have_count(0)
    recurring_card.get_by_role("button", name="删除").click()
    expect(open_tasks).to_contain_text("没有待完成的事项")

    page.locator("#navigation [data-view=chat]").click()
    page.get_by_role("button", name="配置聊天模型").click()
    form = page.locator("#provider-form")
    form.locator("[name=name]").fill("测试供应商（模拟）")
    form.locator("[name=model]").fill("echo-test")
    form.locator("[name=base_url]").fill(provider_url + "/v1/chat/completions")
    form.locator("[name=api_key]").fill("synthetic-in-browser")
    form.get_by_role("button", name="保存模型").click()
    expect(page.locator("#send")).to_be_disabled()
    page.get_by_role("button", name="授权模型请求").click()
    expect(form.locator("[name=model]")).to_have_value("echo-test")
    expect(form.locator("[name=api_key]")).to_be_empty()
    form.locator("[name=authorized]").check()
    form.get_by_role("button", name="保存模型").click()
    expect(page.locator("#notice")).to_have_text("模型配置已保存。")
    expect(page.locator("#send")).to_be_enabled()
    page.locator("#navigation [data-view=models]").click()
    page.get_by_role("button", name="测试连接").click()
    expect(page.locator("#notice")).to_contain_text("模型连接成功")

    page.locator("#navigation [data-view=personality]").click()
    page.locator("#personality [name=name]").fill("ECO 助手")
    page.get_by_role("button", name="保存个性").click()
    expect(page.locator("#notice")).to_have_text("个性配置已保存。")
    page.get_by_role("button", name="新建会话").click()

    def send(text):
        page.locator("#chat-input").fill(text)
        page.locator("#send").click()

    opt_in = page.get_by_label("允许本条消息提议待办")
    expect(opt_in).to_be_disabled()
    send("请记住：我偏好喝茉莉花茶")
    expect(page.locator("#stop")).to_be_visible()
    expect(page.locator(".message.assistant p").last).to_contain_text("分成三步")
    expect(page.locator("#stop")).to_be_hidden()
    expect(page.locator("#chat-feedback")).to_contain_text("已保存到记忆中心")
    expect(page.locator(".message.assistant p").last).to_contain_text("回顾进度")

    page.screenshot(path=artifacts / "eco-alpha-chat.png")

    send("请发一段长回答")
    expect(page.locator(".message.assistant p").last).to_contain_text("分成三步")
    page.locator("#stop").click()
    expect(page.locator("#notice")).to_have_text("已停止生成。")
    expect(page.locator(".message.assistant small").last).to_have_text("已停止")
    assert cancelled.wait(3), "The upstream mock stream was not cancelled"
    page.get_by_role("button", name="重试回答").click()
    expect(page.locator("#stop")).to_be_hidden()
    expect(page.locator(".message.assistant p").last).to_contain_text("回顾进度")

    send("测试服务异常")
    expect(page.locator("#notice")).to_contain_text("429")
    page.get_by_role("button", name="重试回答").click()
    expect(page.locator(".message.assistant p").last).to_contain_text("回顾进度")
    expect(page.locator("#stop")).to_be_hidden()
    page.reload(wait_until="networkidle")
    expect(page.locator(".message.assistant p").last).to_contain_text("回顾进度")

    page.get_by_role("button", name="管理工具权限").click()
    permissions = page.get_by_role("region", name="工具权限")
    expect(permissions.get_by_role("status")).to_have_text("权限已关闭 · 待审批提议 0 条")
    enable_permission = permissions.get_by_role("button", name="开启待办提议权限")
    enable_permission.click()
    expect(permissions.get_by_role("status")).to_have_text("权限已开启 · 待审批提议 0 条")
    page.get_by_role("button", name="新建会话").click()
    expect(opt_in).not_to_be_checked()
    opt_in.check()
    send("请在 2035-03-04 前审阅下周计划，提议一条待办。")
    proposal = page.get_by_role("region", name="新增本机待办").last
    expect(proposal).to_contain_text("等待确认")
    expect(proposal).to_contain_text("审阅下周计划")
    expect(proposal).to_contain_text("2035-03-04")
    expect(opt_in).not_to_be_checked()
    page.screenshot(path=artifacts / "eco-task-approval.png")
    page.locator("#navigation [data-view=tasks]").click()
    expect(open_tasks).to_contain_text("没有待完成的事项")
    page.reload(wait_until="networkidle")
    expect(proposal).to_contain_text("检查已完成的事项")
    proposal.get_by_role("button", name="确认创建").click()
    expect(proposal).to_contain_text("已创建待办")
    opt_in.check()
    send("请提议一条回顾阅读进度的待办。")
    expect(proposal).to_contain_text("回顾阅读进度")
    proposal.get_by_role("button", name="拒绝提议").click()
    expect(proposal).to_contain_text("已拒绝提议")
    page.locator("#navigation [data-view=tasks]").click()
    expect(open_tasks).to_contain_text("审阅下周计划")
    expect(open_tasks).not_to_contain_text("回顾阅读进度")

    page.locator("#navigation [data-view=chat]").click()
    opt_in.check()
    send("请提议一条待办，用于测试撤销权限。")
    revoked = page.get_by_role("region", name="新增本机待办").filter(has_text="测试撤销权限")
    expect(revoked).to_contain_text("等待确认")
    observer = page.context.new_page()
    observer.goto(origin, wait_until="networkidle")
    other_card = observer.get_by_role("region", name="新增本机待办").filter(has_text="测试撤销权限")
    expect(other_card).to_contain_text("等待确认")
    page.locator("#navigation [data-view=system]").click()
    expect(permissions.get_by_role("status")).to_have_text("权限已开启 · 待审批提议 1 条")
    permissions.screenshot(path=artifacts / "eco-tool-permissions.png")
    permissions.get_by_role("button", name="关闭并撤销待审批提议").click()
    expect(permissions.get_by_role("status")).to_have_text("权限已关闭 · 待审批提议 0 条")
    expect(page.locator("#notice")).to_contain_text("已撤销 1 条待审批提议")
    expect(page.locator("#audit")).to_contain_text("撤销待审批提议")
    expect(other_card).to_contain_text("已撤销提议")
    expect(observer.get_by_label("允许本条消息提议待办")).to_be_disabled()
    page.locator("#navigation [data-view=chat]").click()
    expect(revoked).to_contain_text("已撤销提议")
    expect(revoked.get_by_role("button", name="确认创建")).to_have_count(0)
    expect(opt_in).to_be_disabled()
    send("检查关闭工具后的普通聊天。")
    expect(page.locator(".message.assistant p").last).to_contain_text("回顾进度")
    expect(page.locator("#stop")).to_be_hidden()
    page.locator("#navigation [data-view=tasks]").click()
    expect(open_tasks).not_to_contain_text("测试撤销权限")

    page.locator("#navigation [data-view=system]").click()
    enable_permission.click()
    expect(permissions.get_by_role("status")).to_have_text("权限已开启 · 待审批提议 0 条")
    expect(observer.get_by_label("允许本条消息提议待办")).to_be_enabled()
    expect(other_card.get_by_role("button", name="确认创建")).to_have_count(0)
    observer.close()
    page.reload(wait_until="networkidle")
    expect(revoked).to_contain_text("已撤销提议")
    expect(revoked.get_by_role("button", name="确认创建")).to_have_count(0)
    expect(opt_in).to_be_enabled()

    page.locator("#navigation [data-view=memory]").click()
    search = page.locator("#memory-search")
    search.fill("茉莉花茶")
    expect(page.locator("#memory-list")).to_contain_text("茉莉花茶")
    page.get_by_role("button", name="编辑").click()
    page.locator("#memory-form [name=content]").fill("我偏好喝淡泡茉莉花茶")
    page.get_by_role("button", name="保存记忆").click()
    expect(page.locator("#memory-list")).to_contain_text("淡泡")
    with page.expect_download() as exported:
        page.get_by_role("button", name="导出 JSON").click()
    assert "淡泡" in exported.value.path().read_text(encoding="utf-8")
    page.get_by_role("button", name="删除").click()
    expect(page.locator("#memory-list")).to_contain_text("没有找到记忆")
    page.locator("#memory-toggle").uncheck()
    expect(page.locator("#new-memory")).to_be_disabled()

    page.locator("#navigation [data-view=models]").click()
    expect(page.locator("#usage")).to_contain_text("已知输入")
    page.locator("#navigation [data-view=system]").click()
    expect(page.locator("#system-info")).to_contain_text("0.1.0-alpha")
    expect(page.locator("#audit")).to_contain_text("删除记忆")
    expect(page.locator("#audit")).to_contain_text("确认并创建待办")
    expect(page.locator("#audit")).to_contain_text("拒绝待办提议")
    expect(page.locator("#audit")).to_contain_text("取消单项提醒")
    privacy = page.locator("[name=share_history]")
    expect(privacy).to_be_checked()
    privacy.uncheck()
    page.get_by_role("button", name="保存隐私设置").click()
    expect(page.locator("#notice")).to_have_text("隐私设置已保存。")
    expect(privacy).not_to_be_checked()
    page.locator("#navigation [data-view=extensions]").click()
    expect(page.locator("#extension-list")).to_contain_text("尚未接入")
    context.close()

    mobile = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    mobile.on("pageerror", lambda error: errors.append(str(error)))
    mobile.goto(origin, wait_until="networkidle")
    mobile.get_by_role("button", name="切换深浅主题").click()
    expect(mobile.locator("html")).to_have_attribute("data-theme", "light")
    assert mobile.evaluate("document.documentElement.scrollWidth") <= 390
    creation = []

    def hold_conversation_creation(route):
        if route.request.method == "POST":
            creation.append(route)
        else:
            route.continue_()

    mobile.route("**/api/conversations", hold_conversation_creation)
    with mobile.expect_request(lambda request: request.method == "POST" and request.url.endswith("/api/conversations")):
        mobile.get_by_role("button", name="新建会话").click()
    expect(mobile.locator("#send")).to_be_disabled()
    creation[0].continue_()
    expect(mobile.locator("#send")).to_be_enabled()
    mobile.unroute("**/api/conversations", hold_conversation_creation)
    mobile.locator("#chat-input").fill("帮我整理今天的计划。")
    mobile.locator("#send").click()
    expect(mobile.locator(".message.assistant p").last).to_contain_text("回顾进度")
    expect(mobile.locator("#stop")).to_be_hidden()
    mobile.screenshot(path=artifacts / "eco-alpha-mobile.png")

    mobile.get_by_label("允许本条消息提议待办").check()
    mobile.locator("#chat-input").fill("请提议一条回顾阅读进度的待办。")
    mobile.locator("#send").click()
    mobile_proposal = mobile.get_by_role("region", name="新增本机待办")
    expect(mobile_proposal).to_contain_text("等待确认")
    assert mobile.evaluate("document.documentElement.scrollWidth") <= 390
    mobile.screenshot(path=artifacts / "eco-task-approval-mobile.png")
    mobile_proposal.get_by_role("button", name="拒绝提议").click()
    expect(mobile_proposal).to_contain_text("已拒绝提议")
    mobile.locator("#navigation [data-view=tasks]").click()
    mobile.get_by_role("button", name="新建待办").click()
    mobile_dialog = mobile.get_by_role("dialog", name="新建待办")
    mobile_dialog.get_by_label("标题").fill("每天回顾学习进度")
    mobile_dialog.get_by_label("提醒频率").select_option("daily")
    mobile_dialog.get_by_label("提醒时间").fill("2032-05-01T18:00")
    mobile.screenshot(path=artifacts / "eco-recurring-reminders-mobile.png")
    mobile_dialog.get_by_role("button", name="保存待办").click()
    expect(mobile.locator("#open-tasks")).to_contain_text("每天回顾学习进度")
    assert mobile.evaluate("document.documentElement.scrollWidth") <= 390

    mobile.locator("#navigation [data-view=system]").click()
    mobile_permissions = mobile.get_by_role("region", name="工具权限")
    expect(mobile_permissions.get_by_role("status")).to_have_text("权限已开启 · 待审批提议 0 条")
    mobile_permissions.screenshot(path=artifacts / "eco-tool-permissions-mobile.png")
    assert mobile.evaluate("document.documentElement.scrollWidth") <= 390
    mobile.close()
    assert not errors, errors


# The browser tests exercise the adapters independently of any installed voices or microphones.
SYNTHETIC_READING = """
        window.readingTest = {
          voices: [
            {name: "Cloud Chinese", lang: "zh-CN", localService: false, default: true},
            {name: "Local Chinese", lang: "zh-CN", localService: true},
            {name: "Local English", lang: "en-US", localService: true},
          ],
          spoken: [], stops: 0,
        };
        Object.defineProperty(window, "speechSynthesis", {value: {
          getVoices: () => readingTest.voices,
          speak: (utterance) => {
            readingTest.spoken.push(utterance);
            if (!readingTest.deferStart) utterance.onstart();
          },
          cancel: () => { readingTest.stops += 1; },
        }});
        Object.defineProperty(window, "SpeechSynthesisUtterance", {value: class {
          constructor(text) { this.text = text; }
        }});
"""

SYNTHETIC_DICTATION = """
        window.dictationTest = {
          availability: {"zh-CN": "downloadable", "en-US": "available"},
          checks: [], installs: [], sessions: [], allowInstall: false, allowLocal: true,
        };
        Object.defineProperty(window, "SpeechRecognition", {value: class {
          get processLocally() { return this.local; }
          set processLocally(value) { this.local = value && dictationTest.allowLocal; }
          static async available(options) {
            dictationTest.checks.push(options);
            return dictationTest.availability[options.langs[0]];
          }
          static async install(options) {
            dictationTest.installs.push(options);
            if (!dictationTest.allowInstall) return false;
            dictationTest.availability[options.langs[0]] = "available";
            return true;
          }
          start() { dictationTest.sessions.push(this); this.onstart(); }
          stop() { this.stopped = true; }
          abort() { this.aborted = true; }
          emit(text, isFinal = true) {
            this.onresult({resultIndex: 0, results: [Object.assign([{transcript: text}], {isFinal})]});
          }
        }});
"""


def test_local_reading(browser, origin, store, artifacts):
    conversation = store.create_conversation()
    store.append_message(conversation["id"], "user", "测试本机朗读")
    long_reply = "这是供本机朗读验证的中文文字。" * 32
    store.append_message(conversation["id"], "assistant", long_reply)
    store.append_message(conversation["id"], "assistant", "A short English reply.")
    store.append_message(conversation["id"], "assistant", "已停止的回复", "stopped")
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.add_init_script(SYNTHETIC_READING)
    page.goto(origin, wait_until="networkidle")
    reading = page.get_by_role("button", name="朗读", exact=True)
    expect(reading).to_have_count(2)
    controls = page.locator("#reading-controls")
    expect(controls).to_be_hidden()
    assert page.evaluate("readingTest.spoken.length") == 0

    reading.first.click()
    expect(controls).to_contain_text("正在本机朗读")
    page.screenshot(path=artifacts / "eco-alpha-read-aloud.png")
    chunks = page.evaluate("""
        () => {
          for (let index = 0; index < readingTest.spoken.length; index++) readingTest.spoken[index].onend();
          return readingTest.spoken.map(({text, voice}) => ({text, voice: voice.name}));
        }
    """)
    assert len(chunks) > 1
    assert all(chunk["voice"] == "Local Chinese" and len(chunk["text"]) <= 181 for chunk in chunks)
    assert "".join(chunk["text"] for chunk in chunks) == long_reply
    expect(controls).to_be_hidden()

    reading.last.click()
    assert page.evaluate("readingTest.spoken.at(-1).voice.name") == "Local English"
    stop = page.get_by_role("button", name="停止朗读")
    stop.click()
    expect(controls).to_be_hidden()
    assert page.evaluate("readingTest.stops") == 1

    reading.first.click()
    count = page.evaluate("readingTest.spoken.length")
    page.locator("#navigation [data-view=tasks]").click()
    expect(controls).to_be_hidden()
    assert page.evaluate("readingTest.stops") == 2
    page.evaluate("readingTest.spoken.at(-1).onend()")
    assert page.evaluate("readingTest.spoken.length") == count

    page.locator("#navigation [data-view=chat]").click()
    reading.last.click()
    page.evaluate("readingTest.spoken.at(-1).onerror()")
    expect(page.locator("#notice")).to_contain_text("本地语音播放失败")
    expect(controls).to_be_hidden()
    page.evaluate("readingTest.voices = readingTest.voices.filter(voice => !voice.localService)")
    count = page.evaluate("readingTest.spoken.length")
    reading.first.click()
    expect(page.locator("#notice")).to_contain_text("未提供本地中文语音")
    expect(controls).to_be_hidden()
    assert page.evaluate("readingTest.spoken.length") == count
    page.close()

    unsupported = browser.new_page()
    unsupported.add_init_script('Object.defineProperty(window, "speechSynthesis", {value: undefined});')
    unsupported.goto(origin, wait_until="networkidle")
    expect(unsupported.locator(".message.assistant p").first).to_contain_text("供本机朗读验证")
    expect(unsupported.get_by_role("button", name="朗读", exact=True)).to_have_count(0)
    unsupported.locator("#navigation [data-view=extensions]").click()
    expect(unsupported.locator("#extension-list")).to_contain_text("当前浏览器不支持本机朗读")
    unsupported.close()


def test_local_dictation(browser, origin, store, artifacts):
    conversation = store.create_conversation()
    store.append_message(conversation["id"], "user", "测试本机语音输入")
    store.append_message(conversation["id"], "assistant", "可以先写一句草稿，再发送。")
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.add_init_script(SYNTHETIC_READING)
    page.add_init_script(SYNTHETIC_DICTATION)
    sent = []
    page.on("request", lambda request: sent.append(request.url) if request.method == "POST" and request.url.endswith("/chat") else None)
    page.goto(origin, wait_until="networkidle")
    expect(page.locator(".message.assistant")).to_contain_text("再发送")
    toggle = page.get_by_role("button", name="语音输入", exact=True)
    panel = page.locator("#dictation-controls")
    status = panel.get_by_role("status")
    start = panel.get_by_role("button", name="开始输入", exact=True)
    download = panel.get_by_role("button", name="下载语音包", exact=True)
    draft = page.locator("#chat-input")
    read = page.get_by_role("button", name="朗读", exact=True)
    expect(panel).to_be_hidden()
    assert page.evaluate("dictationTest.checks.length") == 0
    toggle.click()
    expect(download).to_be_visible()
    assert page.evaluate("dictationTest.installs.length + dictationTest.sessions.length") == 0
    page.get_by_role("button", name="关闭语音输入", exact=True).click()
    expect(panel).to_be_hidden()
    toggle.click()
    download.click()
    expect(status).to_contain_text("下载失败")
    page.evaluate("dictationTest.allowInstall = true")
    download.click()
    expect(start).to_be_visible()
    assert page.evaluate("dictationTest.installs") == [{"langs": ["zh-CN"], "processLocally": True}] * 2
    assert page.evaluate("dictationTest.sessions.length") == 0

    page.get_by_label("识别语言").select_option("en-US")
    expect(start).to_be_visible()
    draft.fill("已有草稿")
    read.click()
    expect(panel).to_be_hidden()
    expect(page.locator("#reading-controls")).to_be_visible()
    toggle.click()
    start.click()
    expect(status).to_contain_text("正在本机识别")
    expect(page.locator("#reading-controls")).to_be_hidden()
    assert page.evaluate("readingTest.stops") == 1
    assert page.evaluate("(({lang, processLocally}) => ({lang, processLocally}))(dictationTest.sessions.at(-1))") == {
        "lang": "en-US", "processLocally": True,
    }
    page.evaluate('dictationTest.sessions.at(-1).emit("interim example", false)')
    expect(draft).to_have_value("已有草稿")
    panel.get_by_role("button", name="停止输入", exact=True).click()
    assert page.evaluate("dictationTest.sessions.at(-1).stopped")
    page.evaluate("""
        () => {
          const session = dictationTest.sessions.at(-1);
          session.emit("A draft from my microphone.");
          session.onend();
        }
    """)
    expect(draft).to_have_value("已有草稿 A draft from my microphone.")
    expect(status).to_contain_text("已填入草稿")
    page.screenshot(path=artifacts / "eco-alpha-dictation.png")

    start.click()
    page.evaluate('dictationTest.sessions.at(-1).onerror({error: "not-allowed"})')
    expect(status).to_contain_text("没有授权")
    start.click()
    read.click()
    expect(panel).to_be_hidden()
    assert page.evaluate("dictationTest.sessions.at(-1).aborted")
    page.evaluate('dictationTest.sessions.at(-1).emit("late result")')
    expect(draft).to_have_value("已有草稿 A draft from my microphone.")

    toggle.click()
    start.click()
    page.locator("#navigation [data-view=tasks]").click()
    assert page.evaluate("dictationTest.sessions.at(-1).aborted")
    page.locator("#navigation [data-view=chat]").click()
    toggle.click()
    start.click()
    page.evaluate("""
        () => {
          Object.defineProperty(document, "hidden", {value: true, configurable: true});
          document.dispatchEvent(new Event("visibilitychange"));
          delete document.hidden;
        }
    """)
    expect(panel).to_be_hidden()
    assert page.evaluate("dictationTest.sessions.at(-1).aborted")
    # When the browser refuses the local setting, the app must never start recognition.
    toggle.click()
    page.evaluate("dictationTest.allowLocal = false")
    previous_starts = page.evaluate("dictationTest.sessions.length")
    start.click()
    expect(status).to_contain_text("无法启用本机识别")
    assert page.evaluate("dictationTest.sessions.length") == previous_starts
    assert page.evaluate("dictationTest.checks.every(options => options.processLocally)")
    assert not sent, sent
    page.close()

    unsupported = browser.new_page()
    unsupported.add_init_script("""
        for (const name of ["SpeechRecognition", "webkitSpeechRecognition"]) {
          Object.defineProperty(window, name, {value: class LegacyRecognition {}});
        }
    """)
    unsupported.goto(origin, wait_until="networkidle")
    expect(unsupported.locator("#toggle-dictation")).to_be_hidden()
    expect(unsupported.locator("#chat-input")).to_be_visible()
    unsupported.locator("#navigation [data-view=extensions]").click()
    expect(unsupported.locator("#extension-list")).to_contain_text("未提供设备端语音识别")
    unsupported.close()


def test_continuous_voice(browser, origin, store, artifacts):
    conversation = store.create_conversation()
    store.append_message(conversation["id"], "user", "测试连续语音")
    store.append_message(conversation["id"], "assistant", "随时可以切回文字。")
    page = browser.new_page(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
    page.add_init_script(SYNTHETIC_READING + SYNTHETIC_DICTATION + """
        dictationTest.availability["zh-CN"] = "available";
        readingTest.deferStart = true;
    """)
    sent = []
    errors = []

    def is_chat(request):
        return request.method == "POST" and request.url.endswith("/chat")

    def record_chat(request):
        if is_chat(request):
            sent.append(request.post_data_json)

    page.on("request", record_chat)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(origin, wait_until="networkidle")
    expect(page.locator(".message.assistant")).to_contain_text("随时可以切回文字")
    toggle = page.get_by_role("button", name="连续语音", exact=True)
    panel = page.get_by_role("region", name="本机连续语音", include_hidden=True)
    status = panel.get_by_role("status")
    start = panel.get_by_role("button", name="开始语音对话", exact=True)
    interrupt = panel.get_by_role("button", name="打断回复", exact=True)
    resume = panel.get_by_role("button", name="继续语音", exact=True)
    hologram = panel.locator("figure.voice-hologram")
    hologram_view = hologram.locator("[data-hologram-view]")
    canvas = hologram.locator("canvas[data-hologram]")
    draft = page.locator("#chat-input")
    draft.fill("我还没发送的草稿")
    expect(panel).to_be_hidden()
    expect(hologram).to_be_hidden()
    assert page.evaluate("dictationTest.sessions.length") == 0
    toggle.click()
    expect(start).to_be_enabled()
    expect(draft).to_be_hidden()
    expect(panel.get_by_role("button", name="返回文字对话")).to_be_focused()
    expect(panel.get_by_label("连续语音语言")).to_have_value("zh-CN")
    expect(panel).to_have_attribute("data-voice-phase", "idle")
    expect(hologram).to_have_attribute("data-hologram-renderer", "canvas")
    expect(canvas).to_be_visible()
    assert page.evaluate("dictationTest.sessions.length") == 0

    def model_frame():
        return canvas.evaluate("""async canvas => {
            await new Promise(requestAnimationFrame);
            await new Promise(requestAnimationFrame);
            const context = canvas.getContext('2d');
            const colors = new Uint32Array(context.getImageData(0, 0, canvas.width, canvas.height).data.buffer);
            const distinct = new Set(colors).size;
            return {distinct, image: canvas.toDataURL()};
        }""")

    idle_frame = model_frame()
    assert idle_frame["distinct"] > 4, "The projection canvas was blank"
    assert model_frame()["image"] == idle_frame["image"], "The projection moved under reduced motion"
    hologram_view.focus()
    expect(hologram_view).to_be_focused()
    hologram_view.press("ArrowRight")
    assert model_frame()["image"] != idle_frame["image"], "ArrowRight did not rotate the model"
    hologram_view.press("Home")
    assert model_frame()["image"] == idle_frame["image"], "Home did not reset the model view"
    frame = hologram_view.bounding_box()
    assert frame is not None
    x, y = frame["x"] + frame["width"] / 2, frame["y"] + frame["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 24, y + 16, steps=4)
    page.mouse.up()
    assert model_frame()["image"] != idle_frame["image"], "Dragging did not rotate the model"
    hologram_view.press("Home")

    start.click()
    expect(status).to_contain_text("正在听你说话")
    expect(panel).to_have_attribute("data-voice-phase", "listening")
    assert page.evaluate("dictationTest.sessions.map(({lang, processLocally}) => ({lang, processLocally}))") == [
        {"lang": "zh-CN", "processLocally": True},
    ]
    expect(draft).to_have_value("我还没发送的草稿")

    page.evaluate("""
        () => {
          const session = dictationTest.sessions.at(-1);
          session.emit("未完成的识别草稿", false);
          session.emit("请提议一条待办，这是语音测试。");
        }
    """)
    expect(status).to_contain_text("正在听你说话")
    assert not sent

    def finish_speaking(text):
        if text:
            page.evaluate("(text) => dictationTest.sessions.at(-1).emit(text)", text)
        with page.expect_request(is_chat) as pending:
            page.evaluate("dictationTest.sessions.at(-1).onend()")
        payload = pending.value.post_data_json
        assert payload["voice_turn"] is True and not payload.get("propose_task"), payload
        return payload["text"]

    assert finish_speaking(None) == "请提议一条待办，这是语音测试。"
    expect(status).to_contain_text("正在准备本机朗读")
    expect(panel).to_have_attribute("data-voice-phase", "thinking")
    page.evaluate("() => { readingTest.deferStart = false; readingTest.spoken.at(-1).onstart(); }")
    expect(status).to_contain_text("正在本机朗读")
    expect(panel).to_have_attribute("data-voice-phase", "speaking")
    speaking_frame = model_frame()
    assert speaking_frame["image"] != idle_frame["image"], "Speaking did not change the projection"
    assert model_frame()["image"] == speaking_frame["image"], "Speaking animated under reduced motion"
    expect(page.get_by_role("region", name="新增本机待办")).to_have_count(0)
    assert page.evaluate("dictationTest.sessions.length") == 1
    assert page.evaluate("readingTest.spoken.at(-1).voice.name") == "Local Chinese"
    page.screenshot(path=artifacts / "eco-continuous-voice.png")
    hologram.screenshot(path=artifacts / "eco-voice-hologram.png")
    page.evaluate("""
        () => {
          for (let index = 0; index < readingTest.spoken.length && index < 20; index++) {
            readingTest.spoken[index].onend();
          }
        }
    """)
    expect(status).to_contain_text("正在听你说话")
    assert page.evaluate("dictationTest.sessions.length") == 2

    assert finish_speaking("请继续整理计划。") == "请继续整理计划。"
    expect(status).to_contain_text("正在本机朗读")
    assert page.evaluate("dictationTest.sessions.length") == 2
    before_interrupt = page.evaluate("readingTest.stops")
    page.evaluate("() => { window.endInterruptedSpeech = readingTest.spoken.at(-1).onend; }")
    interrupt.click()
    expect(status).to_contain_text("语音已暂停")
    expect(panel).to_have_attribute("data-voice-phase", "paused")
    assert page.evaluate("readingTest.stops") > before_interrupt
    page.evaluate("window.endInterruptedSpeech()")
    expect(status).to_contain_text("语音已暂停")
    assert page.evaluate("dictationTest.sessions.length") == 2

    resume.click()
    expect(status).to_contain_text("正在听你说话")
    assert finish_speaking("请发一段长回答，测试语音打断。") == "请发一段长回答，测试语音打断。"
    expect(status).to_contain_text("正在生成回复")
    expect(panel).to_have_attribute("data-voice-phase", "thinking")
    spoken = page.evaluate("readingTest.spoken.length")
    interrupt.click()
    expect(status).to_contain_text("语音已暂停")
    assert page.evaluate("dictationTest.sessions.length") == 3
    assert page.evaluate("readingTest.spoken.length") == spoken

    resume.click()
    expect(status).to_contain_text("正在听你说话")
    page.evaluate('dictationTest.sessions.at(-1).onerror({error: "not-allowed"})')
    expect(status).to_contain_text("语音已暂停")
    resume.click()
    expect(status).to_contain_text("正在听你说话")
    page.evaluate("""
        () => {
          const session = dictationTest.sessions.at(-1);
          const {onresult, onend} = session;
          Object.defineProperty(document, "hidden", {value: true, configurable: true});
          document.dispatchEvent(new Event("visibilitychange"));
          delete document.hidden;
          onresult({resultIndex: 0, results: [Object.assign([{transcript: "过期的识别结果"}], {isFinal: true})]});
          onend();
        }
    """)
    expect(panel).to_be_hidden()
    expect(hologram).to_be_hidden()
    assert page.evaluate("dictationTest.sessions.at(-1).aborted")
    assert len(sent) == 3, sent
    expect(draft).to_have_value("我还没发送的草稿")
    expect(page.locator("#send")).to_be_enabled()
    with page.expect_request(is_chat) as manual:
        page.locator("#send").click()
    assert manual.value.post_data_json["text"] == "我还没发送的草稿"
    assert not manual.value.post_data_json.get("voice_turn")
    expect(page.locator("#stop")).to_be_hidden()
    assert not errors, errors
    page.close()

    mobile = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    mobile.on("pageerror", lambda error: errors.append(str(error)))
    mobile.add_init_script(SYNTHETIC_READING + SYNTHETIC_DICTATION + """
        dictationTest.availability["zh-CN"] = "available";
        window.testLocalVoices = readingTest.voices;
        readingTest.voices = [];
    """)
    mobile.goto(origin, wait_until="networkidle")
    mobile.get_by_role("button", name="切换深浅主题").click()
    mobile.get_by_role("button", name="连续语音", exact=True).click()
    mobile_panel = mobile.get_by_role("region", name="本机连续语音")
    expect(mobile_panel.get_by_role("status")).to_contain_text("未找到所选语言的本地音源")
    assert mobile.evaluate("dictationTest.sessions.length") == 0
    mobile.evaluate("readingTest.voices = testLocalVoices")
    mobile_panel.get_by_label("连续语音语言").select_option("en-US")
    expect(mobile_panel.get_by_role("button", name="开始语音对话")).to_be_enabled()
    expect(mobile_panel.locator("canvas[data-hologram]")).to_be_in_viewport()
    assert mobile.evaluate("document.documentElement.scrollWidth") <= 390
    mobile.screenshot(path=artifacts / "eco-continuous-voice-mobile.png")
    mobile_panel.get_by_role("button", name="开始语音对话").click()
    expect(mobile_panel).to_have_attribute("data-voice-phase", "listening")
    mobile_canvas = mobile_panel.locator("canvas[data-hologram]")
    assert mobile_canvas.evaluate("""async canvas => {
        await new Promise(requestAnimationFrame);
        const first = canvas.toDataURL();
        await new Promise(resolve => setTimeout(resolve, 180));
        return canvas.toDataURL() !== first;
    }"""), "The active hologram did not animate"
    mobile_panel.get_by_role("button", name="返回文字对话").click()
    expect(mobile_panel).to_be_hidden()
    assert mobile.evaluate("dictationTest.sessions.length === 1 && dictationTest.sessions[0].aborted")
    mobile.close()

    fallback = browser.new_page(viewport={"width": 390, "height": 844})
    fallback.on("pageerror", lambda error: errors.append(str(error)))
    fallback.add_init_script("""
        for (const name of ['SpeechRecognition', 'webkitSpeechRecognition']) {
            Object.defineProperty(window, name, { value: undefined });
        }
        const getContext = HTMLCanvasElement.prototype.getContext;
        HTMLCanvasElement.prototype.getContext = function (...args) {
            if (this.hasAttribute('data-hologram')) return null;
            return getContext.apply(this, args);
        };
    """)
    fallback.goto(origin, wait_until="networkidle")
    fallback.get_by_role("button", name="连续语音", exact=True).click()
    fallback_panel = fallback.get_by_role("region", name="本机连续语音")
    fallback_hologram = fallback_panel.locator("figure.voice-hologram")
    expect(fallback_hologram).to_be_visible()
    expect(fallback_hologram).to_have_attribute("data-hologram-renderer", "static")
    expect(fallback_hologram.locator("[data-hologram-fallback]")).to_be_visible()
    expect(fallback_hologram.locator("canvas[data-hologram]")).to_be_hidden()
    expect(fallback_panel.get_by_role("button", name="开始语音对话")).to_be_hidden()
    expect(fallback.locator("#chat-input")).to_be_hidden()
    fallback_panel.get_by_role("button", name="返回文字对话").press("Escape")
    expect(fallback.locator("#chat-input")).to_be_visible()
    fallback.close()
    assert not errors, errors


def main():
    artifacts = Path(os.environ.get("ECO_SCREENSHOTS", "artifacts"))
    artifacts.mkdir(parents=True, exist_ok=True)
    upstream, cancelled = mock_provider()
    with tempfile.TemporaryDirectory() as directory, serve(upstream) as provider_url:
        app = create_app(directory, reminder_interval=0.1)
        with serve(app) as origin, sync_playwright() as browser:
            use_chromium = os.environ.get("ECO_CHROMIUM") or shutil.which("chromium")
            chromium = browser.chromium.launch(executable_path=use_chromium)
            test_browser(chromium, origin, provider_url, cancelled, artifacts)
            test_local_reading(chromium, origin, app.state.core.store, artifacts)
            test_local_dictation(chromium, origin, app.state.core.store, artifacts)
            test_continuous_voice(chromium, origin, app.state.core.store, artifacts)
            chromium.close()
    print("Browser smoke passed (synthetic loopback provider and speech events).")


if __name__ == "__main__":
    main()
