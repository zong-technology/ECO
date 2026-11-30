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
    page = browser.new_page(viewport={"width": 1400, "height": 920})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("dialog", lambda dialog: dialog.accept())
    page.goto(origin, wait_until="networkidle")
    expect(page.locator("#service-status")).to_have_text("本地服务在线")
    expect(page.locator("#send")).to_be_disabled()
    page.screenshot(path=artifacts / "eco-alpha-desktop.png")

    page.locator("#navigation [data-view=tasks]").click()
    page.get_by_role("button", name="新建待办").click()
    task_dialog = page.get_by_role("dialog", name="新建待办")
    task_dialog.get_by_label("标题").fill("整理阅读笔记")
    task_dialog.get_by_label("截止日期").fill("2032-09-24")
    task_dialog.get_by_label("备注").fill("把本周的阅读摘录放在一起。")
    task_dialog.get_by_role("button", name="保存待办").click()
    open_tasks = page.locator("#open-tasks")
    completed_tasks = page.locator("#completed-tasks")
    expect(open_tasks).to_contain_text("2032-09-24")
    open_tasks.get_by_role("button", name="编辑").click()
    task_dialog = page.get_by_role("dialog", name="编辑待办")
    task_dialog.get_by_label("标题").fill("整理本周阅读笔记")
    task_dialog.get_by_role("button", name="保存待办").click()
    expect(open_tasks).to_contain_text("整理本周阅读笔记")
    open_tasks.get_by_role("button", name="标为完成").click()
    expect(completed_tasks).to_contain_text("整理本周阅读笔记")
    page.reload(wait_until="networkidle")
    page.locator("#navigation [data-view=tasks]").click()
    expect(completed_tasks).to_contain_text("整理本周阅读笔记")
    completed_tasks.get_by_role("button", name="重开").click()
    expect(open_tasks).to_contain_text("整理本周阅读笔记")
    page.screenshot(path=artifacts / "eco-alpha-tasks.png")
    open_tasks.get_by_role("button", name="删除").click()
    expect(open_tasks).to_contain_text("没有待完成的事项")

    page.locator("#navigation [data-view=chat]").click()
    page.get_by_role("button", name="配置聊天模型").click()
    page.get_by_role("button", name="添加模型").click()
    form = page.locator("#provider-form")
    form.locator("[name=name]").fill("测试供应商（模拟）")
    form.locator("[name=model]").fill("echo-test")
    form.locator("[name=base_url]").fill(provider_url + "/v1")
    form.locator("[name=api_key]").fill("synthetic-in-browser")
    form.locator("[name=authorized]").check()
    form.get_by_role("button", name="保存模型").click()
    expect(page.locator("#notice")).to_have_text("模型配置已保存。")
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
    privacy = page.locator("[name=share_history]")
    expect(privacy).to_be_checked()
    privacy.uncheck()
    page.get_by_role("button", name="保存隐私设置").click()
    expect(page.locator("#notice")).to_have_text("隐私设置已保存。")
    expect(privacy).not_to_be_checked()
    page.locator("#navigation [data-view=extensions]").click()
    expect(page.locator("#extension-list")).to_contain_text("尚未接入")
    page.close()

    mobile = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    mobile.on("pageerror", lambda error: errors.append(str(error)))
    mobile.goto(origin, wait_until="networkidle")
    mobile.get_by_role("button", name="切换深浅主题").click()
    expect(mobile.locator("html")).to_have_attribute("data-theme", "light")
    assert mobile.evaluate("document.documentElement.scrollWidth") <= 390
    mobile.get_by_role("button", name="新建会话").click()
    mobile.locator("#chat-input").fill("帮我整理今天的计划。")
    mobile.locator("#send").click()
    expect(mobile.locator(".message.assistant p").last).to_contain_text("回顾进度")
    expect(mobile.locator("#stop")).to_be_hidden()
    mobile.screenshot(path=artifacts / "eco-alpha-mobile.png")
    mobile.close()
    assert not errors, errors


def main():
    artifacts = Path(os.environ.get("ECO_SCREENSHOTS", "artifacts"))
    artifacts.mkdir(parents=True, exist_ok=True)
    upstream, cancelled = mock_provider()
    with tempfile.TemporaryDirectory() as directory, serve(upstream) as provider_url, serve(create_app(directory)) as origin:
        with sync_playwright() as browser:
            use_chromium = os.environ.get("ECO_CHROMIUM") or shutil.which("chromium")
            chromium = browser.chromium.launch(executable_path=use_chromium)
            test_browser(chromium, origin, provider_url, cancelled, artifacts)
            chromium.close()
    print("Browser smoke passed (synthetic loopback provider).")


if __name__ == "__main__":
    main()
