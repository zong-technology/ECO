import {createDictation} from "./dictation.js";
import {createReadAloud} from "./speech.js";
import {createVoiceConversation} from "./voice.js";

const $ = (query) => document.querySelector(query);
const views = {chat:"对话", tasks:"待办事项", memory:"记忆中心", models:"模型中心", personality:"个性设置", system:"系统设置", extensions:"扩展中心"};
const kinds = {episode:"情景", fact:"事实", preference:"偏好", task:"任务", system:"系统"};
const state = {view:"chat", providers:[], items:[], offset:0, reminderSettings:null, reminderStreamRunning:false};
const scroll = $("#chat-scroll");
const reading = createReadAloud($("#reading-controls"), (message) => notice(message, true));
const dictation = createDictation($("#dictation-controls"), $("#toggle-dictation"), {
  beforeOpen: () => voice.close(),
  beforeStart: reading.stop,
  appendText: (text) => {
    const input = $("#chat-input");
    const separator = input.value && !/\s$/u.test(input.value) ? " " : "";
    const draft = input.value + separator + text;
    if (draft.length > input.maxLength) return false;
    input.value = draft;
    return true;
  },
});
const voice = createVoiceConversation($("#voice-controls"), $("#toggle-voice"), {
  reading,
  beforeOpen: () => { dictation.close(); reading.stop(); },
  onClose: scrollBottom,
  configureModel: () => openProvider(selectedModel()),
  submit: (text, controller) => send({text, voice_turn:true}, controller),
});
const avatarPreview = $("#preview-avatar");
avatarPreview.onclick = () => voice.open(avatarPreview);

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}
function button(text, action) {
  const node = element("button", text, "quiet");
  node.type = "button";
  node.onclick = () => run(action);
  return node;
}
function notice(message = "", failure = false) {
  const node = $("#notice");
  node.hidden = !message;
  node.textContent = message;
  node.toggleAttribute("data-error", failure);
}
async function run(action) {
  try { await action(); }
  catch (error) { notice(error.message, true); }
}
async function api(path, method = "GET", data, { signal, raw } = {}) {
  const headers = {"X-ECO-Request":"1"};
  if (data !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch("/api/" + path, {method, headers, body:JSON.stringify(data), signal});
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw Object.assign(new Error(payload.detail || "请求失败（HTTP " + response.status + "）"), {status:response.status, payload});
  }
  return raw ? response : response.status === 204 ? null : response.json();
}
function readForm(form) {
  return Object.fromEntries([...form.elements].filter((field) => field.name).map((field) => [
    field.name, field.type === "checkbox" ? field.checked : field.type === "number" ? field.valueAsNumber : field.value.trim(),
  ]));
}
function fillForm(form, data) {
  for (const [key, value] of Object.entries(data)) {
    const field = form.elements.namedItem(key);
    if (!field) continue;
    if (field.type === "checkbox") field.checked = Boolean(value);
    else if (field.type === "datetime-local" && value) field.value = localDateInput(new Date(value));
    else field.value = value ?? "";
  }
}
function localDateInput(date) {
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}
function showFormError(form, message) {
  const node = form.querySelector(".form-error");
  node.hidden = !message;
  node.textContent = message;
}
function setTheme() {
  const theme = localStorage.getItem("eco-theme") || "dark";
  document.documentElement.dataset.theme = theme;
  $("#theme").textContent = theme === "dark" ? "浅色主题" : "深色主题";
}
$("#theme").onclick = () => {
  localStorage.setItem("eco-theme", document.documentElement.dataset.theme === "dark" ? "light" : "dark");
  setTheme();
};

async function show(view) {
  if (view !== "chat") {
    voice.close();
    dictation.close();
    reading.stop();
  }
  state.view = view;
  notice();
  for (const key of Object.keys(views)) {
    $("#view-" + key).hidden = key !== view;
    const item = $("#navigation [data-view=" + key + "]");
    if (view === key) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  }
  $("#view-title").textContent = views[view];
  $(".model-picker").hidden = view === "tasks";
  if (view === "chat") void loadTaskPermission(true);
  if (view === "tasks") await loadTaskPage();
  if (view === "memory") await loadMemories();
  if (view === "models") await loadModels(true);
  if (view === "personality") await loadPersonality();
  if (view === "system") await loadSystem();
  if (view === "extensions") await loadExtensions();
}
for (const node of document.querySelectorAll("button[data-view]")) node.onclick = () => run(() => show(node.dataset.view));
for (const node of document.querySelectorAll("button[data-close]")) node.onclick = () => node.closest("dialog").close();
for (const node of document.querySelectorAll("button[data-prompt]")) node.onclick = () => {
  $("#chat-input").value = node.dataset.prompt;
  $("#chat-input").focus();
};

const select = $("#chat-provider");
const proposeTask = $("#chat-propose-task");
const taskPermissionPath = "tools/task-proposals/permission";
const taskPermissionUpdates = window.BroadcastChannel ? new BroadcastChannel("eco-task-permissions") : null;
let taskPermissionVersion = 0;
proposeTask.checked = false;
function selectedModel() {
  return state.providers.find((item) => item.id === select.value);
}
function composerState() {
  const provider = selectedModel();
  const ready = Boolean(provider?.authorized);
  const busy = Boolean(state.turn || state.finalizingTurn || state.switchingConversation);
  proposeTask.disabled = busy || !ready || !state.taskPermission?.enabled || Boolean(state.savingTaskPermission);
  $("#send").disabled = busy || !ready;
  $("#stop").hidden = !state.turn || state.voiceTurn;
  $("#stop").disabled = Boolean(state.turn?.signal.aborted);
  select.disabled = busy || !state.providers.length;
  $("#new-chat").disabled = busy;
  avatarPreview.disabled = busy;
  $("#connect-prompt").hidden = ready;
  $("#connect-prompt button").textContent = provider ? "授权模型请求" : "配置聊天模型";
  $("#suggestions").hidden = !ready;
  $("#chat-rule").textContent = ready ? "请求将发往 " + provider.name + "，对话保存在本机" : "对话保存在本机";
  voice.update(ready ? provider : null, busy);
}
select.onchange = () => {
  voice.close();
  state.model = select.value;
  proposeTask.checked = false;
  composerState();
};

function renderTaskPermission() {
  const permission = state.taskPermission;
  const saving = Boolean(state.savingTaskPermission);
  const enable = $("#enable-task-proposals");
  const revoke = $("#revoke-task-proposals");
  $("#tool-permissions").setAttribute("aria-busy", String(saving));
  $("#task-tool-status").textContent = permission
    ? `${permission.enabled ? "权限已开启" : "权限已关闭"} · 待审批提议 ${permission.pending_count} 条`
    : state.taskPermissionUnavailable ? "暂时无法读取权限。" : "正在读取权限…";
  enable.hidden = !permission || permission.enabled;
  revoke.hidden = !permission || (!permission.enabled && permission.pending_count === 0);
  revoke.textContent = permission?.enabled ? "关闭并撤销待审批提议" : "撤销待审批提议";
  enable.disabled = saving;
  revoke.disabled = saving;
  $("#retry-task-tool-status").hidden = !state.taskPermissionUnavailable;
  $("#chat-tool-permission").hidden = Boolean(permission?.enabled);
  if (!permission?.enabled) proposeTask.checked = false;
  for (const approve of document.querySelectorAll("[data-task-approve]")) {
    approve.disabled = !permission?.enabled || saving;
  }
  composerState();
}

async function loadTaskPermission(refreshProposals = false) {
  if (state.savingTaskPermission) return;
  const version = ++taskPermissionVersion;
  let permission;
  try {
    permission = await api(taskPermissionPath);
  } catch {
    if (version !== taskPermissionVersion) return;
    state.taskPermission = null;
    state.taskPermissionUnavailable = true;
    renderTaskPermission();
    return;
  }
  if (version !== taskPermissionVersion) return;
  const disabledNow = state.taskPermission?.enabled && !permission.enabled;
  state.taskPermission = permission;
  state.taskPermissionUnavailable = false;
  renderTaskPermission();
  if ((disabledNow || refreshProposals) && state.view === "chat" && state.current && !state.turn
      && !state.switchingConversation && state.items.some((item) => item.task_proposal?.status === "awaiting_approval")) {
    await run(() => refreshChat());
  }
}

async function saveTaskPermission(enabled) {
  if (state.savingTaskPermission) return;
  if (!enabled && !window.confirm("关闭权限并撤销所有待审批的待办提议？已创建的待办会保留。")) return;
  ++taskPermissionVersion;
  state.savingTaskPermission = true;
  renderTaskPermission();
  let permission;
  try {
    permission = await api(taskPermissionPath, "PUT", {enabled});
    state.taskPermission = permission;
    state.taskPermissionUnavailable = false;
  } catch (error) {
    state.taskPermission = null;
    state.taskPermissionUnavailable = true;
    throw error;
  } finally {
    state.savingTaskPermission = false;
    renderTaskPermission();
  }
  taskPermissionUpdates?.postMessage(null);
  const detail = permission.revoked_count ? `已撤销 ${permission.revoked_count} 条待审批提议。` : "";
  notice(enabled ? "已开启待办提议权限。" : "已关闭待办提议权限。" + detail);
  if (!enabled && state.current && !state.turn && !state.switchingConversation) {
    await refreshChat().catch(() => {});
  }
  if (state.view === "system") await api("status").then(({audit}) => renderAudit(audit)).catch(() => {});
}

$("#enable-task-proposals").onclick = () => run(() => saveTaskPermission(true));
$("#revoke-task-proposals").onclick = () => run(() => saveTaskPermission(false));
$("#retry-task-tool-status").onclick = () => run(loadTaskPermission);
taskPermissionUpdates?.addEventListener("message", () => void loadTaskPermission(true));

function card(title, description, actions = []) {
  const node = element("article", undefined, "record");
  node.append(element("strong", title), element("p", description));
  if (actions.length) {
    const group = element("div", undefined, "record-actions");
    group.append(...actions);
    node.append(group);
  }
  return node;
}
function records(target, items, empty) {
  $(target).replaceChildren(...(items.length ? items : [element("p", empty)]));
}

const providerForm = $("#provider-form");
function openProvider(provider = null) {
  state.editProvider = provider?.id;
  providerForm.reset();
  if (provider) fillForm(providerForm, provider);
  $("#key-hint").textContent = provider?.has_key ? "密钥已加密。留空保留，或选择清除。" : "可留空用于无需密钥的本地模型。";
  providerForm.elements.clear_key.disabled = !provider?.has_key;
  showFormError(providerForm, "");
  $("#provider-dialog").showModal();
}
$("#add-provider").onclick = () => openProvider();
$("#connect-prompt button").onclick = () => openProvider(selectedModel());
providerForm.elements.base_url.oninput = () => { providerForm.elements.authorized.checked = false; };
providerForm.onsubmit = async (event) => {
  event.preventDefault();
  const data = readForm(providerForm);
  data.api_key ||= null;
  const id = state.editProvider;
  try {
    const saved = await api(id ? "providers/" + id : "providers", id ? "PUT" : "POST", data);
    if (state.view === "chat") state.model = saved.id;
  }
  catch (error) { showFormError(providerForm, error.message); return; }
  $("#provider-dialog").close();
  providerForm.reset();
  await run(async () => {
    await loadModels(state.view === "models");
    notice("模型配置已保存。");
  });
};

async function loadModels(renderPage = false) {
  const response = await api("providers");
  state.providers = response.items;
  state.defaultModel = response.default_id;
  select.replaceChildren(...state.providers.map((item) => new Option(item.name + " · " + item.model, item.id)));
  if (!select.options.length) select.add(new Option("未配置模型", ""));
  select.value = state.model || state.defaultModel || select.options[0].value;
  composerState();
  if (!renderPage) return;
  records("#providers", state.providers.map((item) => {
    const isDefault = item.id === state.defaultModel;
    const actions = [button("编辑", () => openProvider(item)), button("测试连接", async () => {
      notice("正在测试模型连接…");
      await api("providers/" + item.id + "/test", "POST");
      notice("模型连接成功，供应商返回了文本。");
    })];
    if (!isDefault) actions.push(button("设为默认", async () => {
      await api("providers/" + item.id + "/default", "PUT");
      state.model = null;
      await loadModels(true);
      notice("已更新默认模型。");
    }));
    return card(item.name + " · " + item.model, [
      isDefault ? "默认模型" : "", item.authorized ? "已授权" : "待授权", item.has_key ? "已保存密钥" : "无密钥",
    ].filter(Boolean).join(" · "), actions);
  }), "还没有模型配置。");
  const usage = await api("usage");
  records("#usage", usage.items.map((entry) => card(
    (state.providers.find((item) => item.id === entry.provider_id)?.name || "历史供应商") + " · " + entry.model,
    ["请求 " + entry.attempts + " 次", "已知输入 " + (entry.input_tokens ?? "未知"),
      "已知输出 " + (entry.output_tokens ?? "未知"), "用量不完整 " + entry.unknown + " 次"].join(" · "),
  )), "还没有对话用量。");
}

async function listConversations() {
  const items = await api("conversations");
  $("#conversations").replaceChildren(...(items.length ? items.map((item) => {
    const node = button(item.title, () => openConversation(item.id));
    node.title = item.title;
    if (item.id === state.current) node.setAttribute("aria-current", "true");
    return node;
  }) : [element("small", "还没有历史会话")]));
  return items;
}
function scrollBottom() { scroll.scrollTop = scroll.scrollHeight; }

function taskProposalCard(proposal, conversation) {
  const node = element("section", undefined, "task-proposal");
  const descriptions = {
    awaiting_approval:"等待确认。确认后会创建这条本机待办。",
    succeeded:"已创建待办",
    cancelled:"已拒绝提议",
  };
  const heading = element("h3", "新增本机待办");
  heading.id = "proposal-" + proposal.id;
  node.setAttribute("aria-labelledby", heading.id);
  const details = element("dl");
  const {title, notes, due_on, remind_at} = proposal.details;
  const reminder = remind_at ? new Date(remind_at).toLocaleString(undefined, {dateStyle:"short", timeStyle:"long"}) : "未设置";
  for (const [label, value] of [["标题", title], ["备注", notes || "无"], ["截止日期", due_on || "未设置"], ["提醒时间", reminder]]) {
    details.append(element("dt", label), element("dd", value));
  }
  node.append(heading, details, element("div", proposal.revoked ? "已撤销提议" : descriptions[proposal.status]));
  if (proposal.status !== "awaiting_approval") return node;

  const actions = element("div", undefined, "record-actions");
  function replace(next) {
    if (state.current !== conversation) return;
    const message = state.items.find((item) => item.task_proposal?.id === next.id);
    if (message) message.task_proposal = next;
    document.getElementById(heading.id)?.closest(".task-proposal")?.replaceWith(taskProposalCard(next, conversation));
  }
  async function decide(action) {
    actions.inert = true;
    try {
      const next = await api(`conversations/${conversation}/task-proposals/${proposal.id}`, "PUT", {action});
      replace(next);
      notice(descriptions[next.status] + "。");
    } catch (error) {
      if (error.status === 409 && error.payload.proposal) replace(error.payload.proposal);
      throw error;
    } finally {
      actions.inert = false;
      void loadTaskPermission();
    }
  }
  const approve = button("确认创建", () => decide("approve"));
  approve.className = "primary";
  approve.dataset.taskApprove = "";
  approve.disabled = !state.taskPermission?.enabled || Boolean(state.savingTaskPermission);
  actions.append(approve, button("拒绝提议", () => decide("reject")));
  node.append(actions);
  return node;
}

function bubble(message) {
  const node = element("article", undefined, "message " + message.role);
  const head = element("div", message.role === "user" ? "你" : state.personality?.name || "ECO", "message-head");
  const body = element("p", message.content);
  if (message.content || message.status === undefined) {
    head.append(button("复制", async () => {
      await navigator.clipboard.writeText(body.textContent);
      notice("已复制消息。");
    }));
    if (reading.supported && message.role === "assistant" && message.status === "complete") {
      head.append(button("朗读", () => {
        notice();
        voice.close();
        dictation.close();
        reading.play(message.content);
      }));
    }
    node.append(head, body);
  } else {
    node.append(head);
  }
  if (message.task_proposal) node.append(taskProposalCard(message.task_proposal, state.current));
  if (message.status === "stopped") node.append(element("small", "已停止"));
  if (message.status === "failed") node.append(element("small", "生成未完成"));
  return node;
}
function renderMessages(move = true) {
  $("#empty-chat").hidden = Boolean(state.turn) || state.items.length > 0;
  $("#older").hidden = !state.hasOlder;
  $("#messages").replaceChildren(...state.items.map(bubble));
  if (move) scrollBottom();
}
function retry(userId) {
  if (!userId || $("#retry")) return;
  const node = button("重试回答", () => send({retry_id:userId}));
  node.id = "retry";
  $("#chat-feedback").append(node);
}
async function refreshChat(id = state.current) {
  const value = await api("conversations/" + id + "/messages");
  if (state.current !== id || state.turn) return;
  state.items = value.items;
  state.hasOlder = value.has_more;
  renderMessages();
  const last = state.items.at(-1);
  if (last?.role === "user") retry(last.id);
  else if (last && last.status !== "complete") retry(state.items.findLast((item) => item.role === "user")?.id);
}
async function openConversation(id) {
  if (state.turn || state.finalizingTurn) { notice("请先停止或等待当前回答。"); return; }
  if (state.switchingConversation) return;
  voice.close();
  state.switchingConversation = true;
  composerState();
  try {
    const isNew = !id;
    if (isNew) id = (await api("conversations", "POST")).id;
    if (id !== state.current) {
      dictation.close();
      reading.stop();
      proposeTask.checked = false;
    }
    await show("chat");
    state.current = id;
    localStorage.setItem("eco-conversation", id);
    $("#chat-feedback").replaceChildren();
    if (isNew) $("#chat-input").value = "";
    await refreshChat(id);
    await listConversations();
    if (isNew) $("#chat-input").focus();
  } finally {
    state.switchingConversation = false;
    composerState();
  }
}
$("#new-chat").onclick = () => run(() => openConversation());
$("#older").onclick = () => run(async () => {
  const id = state.current;
  const distance = scroll.scrollHeight - scroll.scrollTop;
  const value = await api("conversations/" + id + "/messages?before=" + state.items[0].id);
  if (id !== state.current || state.turn) return;
  state.items.unshift(...value.items);
  state.hasOlder = value.has_more;
  renderMessages(false);
  scroll.scrollTop = scroll.scrollHeight - distance;
});

async function readEvents(response, action) {
  let buffer = "";
  for await (const chunk of response.body.pipeThrough(new TextDecoderStream())) {
    buffer += chunk;
    const lines = buffer.split("\n");
    buffer = lines.pop();
    for (const line of lines) if (line) action(JSON.parse(line));
  }
  if (buffer.trim()) action(JSON.parse(buffer));
}
async function waitForRelease() {
  for (let index = 0; index < 15; index += 1) {
    if (!(await api("status")).active_conversations) return;
    await new Promise((resolve) => setTimeout(resolve, 70));
  }
}
async function send(data, turn = new AbortController()) {
  if (state.turn || state.finalizingTurn || state.switchingConversation || turn.signal.aborted) return;
  if (data.propose_task && (!state.taskPermission?.enabled || state.savingTaskPermission)) {
    notice("请先在系统设置开启待办提议权限。", true);
    return;
  }
  if (!state.providers.some((item) => item.id === select.value && item.authorized)) {
    notice("请先在模型中心授权模型请求。", true);
    return;
  }
  if (!data.voice_turn) voice.close();
  dictation.close();
  reading.stop();
  proposeTask.checked = false;
  state.turn = turn;
  state.voiceTurn = Boolean(data.voice_turn);
  composerState();
  let completion;
  let started = false;
  let outputStarted = false;
  let userId = data.retry_id;
  const output = bubble({role:"assistant", content:"正在生成…"});
  const body = output.querySelector("p");
  $("#chat-feedback").replaceChildren();
  $("#empty-chat").hidden = true;
  notice();
  try {
    if (!state.current) {
      const conversation = await api("conversations", "POST", undefined, {signal:turn.signal});
      state.current = conversation.id;
      localStorage.setItem("eco-conversation", state.current);
    }
    if (data.text) $("#messages").append(bubble({role:"user", content:data.text}));
    $("#messages").append(output);
    scrollBottom();
    const response = await api("conversations/" + state.current + "/chat", "POST", {...data, provider_id:select.value},
      {signal:turn.signal, raw:true});
    await readEvents(response, (event) => {
      if (event.type === "start") {
        started = true;
        userId = event.user_id;
        if (!data.voice_turn && data.text && $("#chat-input").value.trim() === data.text) $("#chat-input").value = "";
      }
      if (event.type === "delta") {
        if (!outputStarted) body.textContent = "";
        outputStarted = true;
        body.append(event.text);
        scrollBottom();
      }
      if (event.type === "memory_saved") $("#chat-feedback").append(element("p", event.created ? "已保存到记忆中心。" : "此记忆已存在。"));
      if (event.type === "memory_candidate") $("#chat-feedback").append(button("审核并保存记忆", () => openMemory(event.memory)));
      if (event.type === "task_proposed") body.textContent = "待办已准备，等待确认。";
      if (event.type === "error") notice(event.message, true);
      if (event.type === "done") completion = event.status;
    });
    if (!completion) notice("连接中断，可重试这条消息。", true);
  } catch (error) {
    if (error.name === "AbortError") {
      if (!data.voice_turn) notice("已停止生成。");
    }
    else notice(error.message, true);
  } finally {
    try {
      if (turn.signal.aborted && started) await waitForRelease();
    } catch (error) {
      notice(error.message, true);
    }
    state.finalizingTurn = true;
    state.turn = null;
    try {
      if (state.current) await run(async () => { await refreshChat(); await listConversations(); });
      else renderMessages();
      if (!completion && userId && state.items.at(-1)?.status !== "complete") retry(userId);
      if (data.propose_task) void loadTaskPermission();
    } finally {
      state.finalizingTurn = false;
      state.voiceTurn = false;
      composerState();
    }
  }
  if (completion === "complete" && outputStarted && !turn.signal.aborted) return body.textContent;
}
$("#stop").onclick = () => { state.turn?.abort(); composerState(); };
$("#composer").onsubmit = (event) => {
  event.preventDefault();
  const text = $("#chat-input").value.trim();
  if (text) run(() => send({text, propose_task:proposeTask.checked}));
};
$("#chat-input").onkeydown = (event) => {
  if (event.key === "Enter" && (event.ctrlKey || event.metaKey) && !event.isComposing) {
    event.preventDefault();
    $("#composer").requestSubmit();
  }
};

const memoryForm = $("#memory-form");
$("#memory-filter").add(new Option("全部分类", ""));
for (const [key, title] of Object.entries(kinds)) {
  $("#memory-filter").add(new Option(title, key));
  memoryForm.elements.kind.add(new Option(title, key));
}
function openMemory(memory = null) {
  state.editMemory = memory?.id;
  memoryForm.reset();
  if (memory) fillForm(memoryForm, memory);
  showFormError(memoryForm, "");
  $("#memory-dialog").showModal();
}
$("#new-memory").onclick = () => openMemory();
let revision = 0;
async function loadMemories(more = false) {
  const renderId = ++revision;
  const offset = more ? state.offset : 0;
  const query = new URLSearchParams({q:$("#memory-search").value.trim(), offset});
  if ($("#memory-filter").value) query.set("kind", $("#memory-filter").value);
  const [result, privacy] = await Promise.all([api("memories?" + query), api("privacy")]);
  if (renderId !== revision) return;
  state.offset = offset + result.items.length;
  $("#more-memory").hidden = !result.has_more;
  $("#memory-toggle").checked = privacy.memory_enabled;
  $("#new-memory").disabled = !privacy.memory_enabled;
  const cards = result.items.map((item) => {
    const node = card([kinds[item.kind], item.sensitivity === "private" ? "私密" : "普通", item.active ? "有效" : "停用"].join(" · "),
      item.content, [button("编辑", () => openMemory(item)), button("删除", async () => {
        if (!window.confirm("永久删除这条记忆？")) return;
        await api("memories/" + item.id, "DELETE");
        await loadMemories();
        notice("记忆已删除。");
      })]);
    node.append(element("small", "重要度 " + item.importance + " · 可信度 " + item.confidence + " · " + new Date(item.updated_at).toLocaleString()));
    return node;
  });
  if (more) $("#memory-list").append(...cards);
  else records("#memory-list", cards, "没有找到记忆。");
}
let searchTimer;
$("#memory-search").oninput = () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => run(loadMemories), 180);
};
$("#memory-filter").onchange = () => run(loadMemories);
$("#more-memory").onclick = () => run(() => loadMemories(true));
$("#memory-toggle").onchange = (event) => run(async () => {
  const enabled = event.target.checked;
  await api("privacy", "PUT", {...await api("privacy"), memory_enabled:enabled});
  await loadMemories();
  notice(enabled ? "已启用记忆。" : "已停用记忆保存和检索。");
});
$("#export-memory").onclick = () => run(async () => {
  if (!window.confirm("导出的 JSON 含全部记忆，包括私密分类。继续？")) return;
  const response = await api("memories/export", "GET", undefined, {raw:true});
  const url = URL.createObjectURL(await response.blob());
  const link = element("a");
  link.href = url;
  link.download = "eco-memories.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
memoryForm.onsubmit = async (event) => {
  event.preventDefault();
  const data = readForm(memoryForm);
  const id = state.editMemory;
  try {
    await api(id ? "memories/" + id : "memories", id ? "PUT" : "POST", data).catch((error) => {
      if (!id && error.status === 409 && error.payload.existing &&
          window.confirm("已有记忆：" + error.payload.existing.content + "\n确定替换为本次内容？")) {
        return api("memories", "POST", {...data, replace_conflict:true});
      }
      throw error;
    });
  } catch (error) { showFormError(memoryForm, error.message); return; }
  $("#memory-dialog").close();
  await run(async () => {
    if (state.view === "memory") await loadMemories();
    notice("记忆已保存。");
  });
};

const taskDialog = $("#task-dialog");
const taskForm = $("#task-form");
const repeatLabels = {daily:"每天", weekly:"每周"};
let taskEdit;
let nextTaskRefresh = Infinity;

function updateReminderField() {
  const fields = taskForm.elements;
  const recurring = Boolean(fields.reminder_repeat.value);
  fields.remind_at.required = recurring;
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  $("#task-reminder-time-hint").textContent = recurring
    ? `按开始时间的当地时刻重复。修改时间或频率后使用当前设备时区 ${zone || "（未识别）"}。`
    : "按设备本地时间设置";
}

taskForm.elements.reminder_repeat.onchange = updateReminderField;

function openTask(task = {}) {
  taskForm.reset();
  fillForm(taskForm, task);
  taskEdit = {task, start:taskForm.elements.remind_at.value};
  updateReminderField();
  $("#task-dialog-title").textContent = task.id ? "编辑待办" : "新建待办";
  showFormError(taskForm, "");
  taskDialog.showModal();
}

async function updateTaskReminder(task, action) {
  if (action === "cancel" && !window.confirm("取消这条待办的提醒？待办本身会保留。")) return;
  await api(`tasks/${task.id}/reminder`, "PATCH", {action});
  await loadTaskPage();
  notice({pause:"已暂停提醒。", resume:"已恢复提醒。", cancel:"已取消提醒。"}[action]);
}

async function loadTaskPage() {
  await Promise.all([loadTasks(), loadDueReminders()]);
}

let taskListVersion = 0;
async function loadTasks() {
  const version = ++taskListVersion;
  const {items} = await api("tasks");
  if (version !== taskListVersion) return;
  const pending = [];
  const completed = [];
  nextTaskRefresh = Infinity;
  for (const task of items) {
    const isComplete = Boolean(task.completed_at);
    const date = task.due_on ? "截止日期 " + task.due_on : "";
    const repeat = repeatLabels[task.reminder_repeat];
    let reminder = "";
    if (task.remind_at) {
      reminder = repeat ? `${repeat}提醒 · ${task.reminder_timezone}` : "提醒时间 " + new Date(task.remind_at).toLocaleString();
      if (task.reminder_paused) reminder += " · 已暂停";
      else if (repeat && task.next_reminder_at) {
        const next = new Date(task.next_reminder_at);
        reminder += "\n下次提醒 " + next.toLocaleString();
        nextTaskRefresh = Math.min(nextTaskRefresh, next.getTime());
      }
    }
    const actions = [
      button("编辑", () => openTask(task)),
      button(isComplete ? "重开" : "标为完成", async () => {
        await api("tasks/" + task.id + "/status", "PATCH", {completed:!isComplete});
        await loadTaskPage();
        notice(isComplete ? "待办已重开。" : "待办已完成。");
      }),
    ];
    if (task.remind_at) {
      if (!isComplete) actions.push(button(task.reminder_paused ? "恢复提醒" : "暂停提醒",
        () => updateTaskReminder(task, task.reminder_paused ? "resume" : "pause")));
      actions.push(button("取消提醒", () => updateTaskReminder(task, "cancel")));
    }
    actions.push(button("删除", async () => {
      if (!window.confirm("永久删除这条待办？")) return;
      await api("tasks/" + task.id, "DELETE");
      await loadTaskPage();
      notice("待办已删除。");
    }));
    const group = isComplete ? completed : pending;
    group.push(card(task.title, [date, reminder, task.notes].filter(Boolean).join("\n"), actions));
  }
  records("#open-tasks", pending, "没有待完成的事项。");
  records("#completed-tasks", completed, "没有已完成的事项。");
}

let reminderListVersion = 0;
async function loadDueReminders() {
  const version = ++reminderListVersion;
  const settings = await api("tasks/reminders");
  if (version !== reminderListVersion) return null;
  const control = $("#task-reminders-enabled");
  const quietForm = $("#quiet-hours");
  state.reminderSettings = {
    enabled:settings.enabled, quiet_enabled:settings.quiet_enabled,
    quiet_start:settings.quiet_start.slice(0, 5), quiet_end:settings.quiet_end.slice(0, 5),
  };
  if (document.activeElement !== control) control.checked = settings.enabled;
  if (!quietForm.contains(document.activeElement)) fillForm(quietForm, state.reminderSettings);
  const quiet = quietHoursActive(state.reminderSettings);
  const panel = $("#task-reminder-panel");
  panel.hidden = !settings.enabled || !settings.items.length;
  if (quiet && settings.items.length) {
    records("#due-reminders", [element("p", `免打扰中，${settings.items.length} 条提醒会在时段结束后显示。`)]);
    return settings;
  }
  records("#due-reminders", settings.items.map((task) => card(
    task.title,
    [repeatLabels[task.reminder_repeat], new Date(task.occurrence_at).toLocaleString()].filter(Boolean).join(" · "),
    [button("已查看", async () => {
      try {
        await api(`tasks/${task.id}/reminder/ack`, "POST", {occurrence_id:task.occurrence_id});
      } catch (error) {
        if (error.status === 404 || error.status === 409) await loadDueReminders();
        throw error;
      }
      await loadDueReminders();
    })],
  )), "");
  return settings;
}

function quietHoursActive(settings) {
  if (!settings.quiet_enabled) return false;
  const minutes = (value) => Number(value.slice(0, 2)) * 60 + Number(value.slice(3, 5));
  const start = minutes(settings.quiet_start);
  const end = minutes(settings.quiet_end);
  const now = new Date();
  const current = now.getHours() * 60 + now.getMinutes();
  if (start === end) return true;
  return start < end ? current >= start && current < end : current >= start || current < end;
}

async function saveReminderSettings(changes, message) {
  const saved = await api("tasks/reminders", "PUT", {...state.reminderSettings, ...changes});
  state.reminderSettings = {
    enabled:saved.enabled, quiet_enabled:saved.quiet_enabled,
    quiet_start:saved.quiet_start.slice(0, 5), quiet_end:saved.quiet_end.slice(0, 5),
  };
  await loadDueReminders();
  notice(message);
}

function updateNotificationPermission() {
  const button = $("#enable-system-notifications");
  const status = $("#notification-permission");
  if (!window.isSecureContext || !("Notification" in window)) {
    button.hidden = true;
    status.textContent = "当前浏览器不支持本机系统通知。";
    return;
  }
  if (Notification.permission === "granted") {
    button.hidden = true;
    status.textContent = "已授权。ECO 服务运行期间，浏览器后台可显示到期提醒。";
    listenForReminderEvents();
  } else if (Notification.permission === "denied") {
    button.hidden = true;
    status.textContent = "浏览器已拒绝通知；可在浏览器站点权限中修改。";
  } else {
    button.hidden = false;
    status.textContent = "默认关闭，点击后由浏览器请求通知权限。";
  }
}

async function listenForReminderEvents() {
  if (state.reminderStreamRunning || !("Notification" in window)
      || Notification.permission !== "granted") return;
  state.reminderStreamRunning = true;
  while (Notification.permission === "granted") {
    try {
      const response = await fetch("/api/tasks/reminders/events", {
        headers:{"X-ECO-Request":"1"}, cache:"no-store",
      });
      if (!response.ok || !response.body) throw new Error("提醒连接暂不可用");
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      while (Notification.permission === "granted") {
        const {done, value} = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, {stream:true});
        let boundary;
        while ((boundary = buffer.search(/\r?\n\r?\n/u)) >= 0) {
          const block = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary).replace(/^\r?\n\r?\n/u, "");
          const line = block.split(/\r?\n/u).find((item) => item.startsWith("data:"));
          if (!line) continue;
          const reminder = JSON.parse(line.slice(5).trim());
          const settings = await loadDueReminders();
          if (!settings?.enabled || quietHoursActive(state.reminderSettings) || !document.hidden) continue;
          const current = settings.items.find((item) => item.occurrence_id === reminder.occurrence_id);
          if (!current) continue;
          const notification = new Notification("ECO 待办提醒", {
            body:current.title, tag:"eco-task-" + current.id,
          });
          notification.onclick = () => {
            window.focus();
            notification.close();
            run(() => show("tasks"));
          };
        }
      }
    } catch (error) {
      if (Notification.permission !== "granted") break;
      await new Promise((resolve) => window.setTimeout(resolve, 3000));
    }
  }
  state.reminderStreamRunning = false;
}

$("#enable-system-notifications").onclick = () => run(async () => {
  const permission = await Notification.requestPermission();
  updateNotificationPermission();
  if (permission !== "granted") notice("系统通知未启用；ECO 页面内仍可查看到期提醒。");
});
updateNotificationPermission();

$("#task-reminders-enabled").onchange = (event) => run(async () => {
  try {
    await saveReminderSettings({enabled:event.target.checked},
      event.target.checked ? "本机提醒已开启。" : "本机提醒已暂停。");
  } catch (error) {
    event.target.checked = state.reminderSettings.enabled;
    throw error;
  }
});
$("#quiet-hours").onsubmit = (event) => {
  event.preventDefault();
  const settings = readForm(event.target);
  run(() => saveReminderSettings(settings, "免打扰设置已保存。"));
};
function refreshVisibleReminders() {
  if (document.hidden) return;
  const refresh = state.view === "tasks" && Date.now() >= nextTaskRefresh ? loadTaskPage : loadDueReminders;
  refresh().catch(() => {});
}
window.setInterval(refreshVisibleReminders, 30000);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) {
    updateNotificationPermission();
    if (state.view === "chat" || state.view === "system") void loadTaskPermission(true);
  }
  refreshVisibleReminders();
});

$("#add-task").onclick = () => openTask();
taskDialog.oncancel = (event) => {
  if (taskForm.inert) event.preventDefault();
};
taskForm.onsubmit = async (event) => {
  event.preventDefault();
  if (taskForm.inert) return;
  const {id, remind_at, reminder_repeat} = taskEdit.task;
  const data = readForm(taskForm);
  data.due_on ||= null;
  if (id && taskEdit.start === data.remind_at && (reminder_repeat || "") === data.reminder_repeat) {
    data.remind_at = remind_at ?? null;
    delete data.reminder_repeat;
  } else {
    const start = data.remind_at ? new Date(data.remind_at) : null;
    if (start && (!Number.isFinite(start.getTime()) || localDateInput(start) !== data.remind_at)) {
      showFormError(taskForm, "这个当地时间不可用，请重新选择提醒时间。");
      return;
    }
    data.remind_at = start?.toISOString() ?? null;
    data.reminder_repeat ||= null;
    data.reminder_timezone = data.reminder_repeat ? Intl.DateTimeFormat().resolvedOptions().timeZone : null;
    if (data.reminder_repeat && !data.reminder_timezone) {
      showFormError(taskForm, "无法识别设备时区，请检查系统时区设置。");
      return;
    }
  }
  taskForm.inert = true;
  try {
    await api(id ? "tasks/" + id : "tasks", id ? "PUT" : "POST", data);
  } catch (error) {
    showFormError(taskForm, error.message);
    return;
  } finally {
    taskForm.inert = false;
  }
  taskDialog.close();
  await run(async () => {
    await loadTaskPage();
    notice("待办已保存。");
  });
};

async function loadPersonality() {
  const form = $("#personality");
  form.inert = true;
  state.personality = await api("personality");
  fillForm(form, state.personality);
  form.inert = false;
}
$("#personality").onsubmit = (event) => {
  event.preventDefault();
  run(async () => {
    state.personality = await api("personality", "PUT", readForm(event.target));
    if (!state.turn) renderMessages(false);
    notice("个性配置已保存。");
  });
};
function statusInfo(status) {
  $("#service-status").textContent = status.status === "ready" ? "本地服务在线" : "服务不可用";
  $("#status-dot").toggleAttribute("data-ready", status.status === "ready");
}
async function loadSystem() {
  const form = $("#privacy");
  form.inert = true;
  const [status, privacy] = await Promise.all([api("status"), api("privacy"), loadTaskPermission()]);
  statusInfo(status);
  $("#system-info").replaceChildren(element("h3", "ECO " + status.version),
    element("p", "本地服务在线 · " + status.active_conversations + " 个会话正在生成"),
    element("p", "数据目录：" + status.data_directory));
  fillForm(form, privacy);
  form.inert = false;
  renderAudit(status.audit);
}
function renderAudit(audit) {
  const names = {
    "model.probe.ok":"模型连接成功", "model.saved":"保存模型", "model.default_changed":"切换默认模型",
    "personality.saved":"保存个性", "privacy.saved":"保存隐私", "memory.saved":"保存记忆",
    "memory.updated":"更新记忆", "memory.deleted":"删除记忆",
    "task.created":"新增待办", "task.updated":"更新待办", "task.completed":"完成待办",
    "task.reopened":"重开待办", "task.deleted":"删除待办",
    "task.reminders_enabled":"开启本机提醒", "task.reminders_paused":"暂停本机提醒",
    "task.reminder_acknowledged":"确认待办提醒", "task.quiet_hours_updated":"更新免打扰时段",
    "task.reminder_paused":"暂停单项提醒", "task.reminder_resumed":"恢复单项提醒",
    "task.reminder_cancelled":"取消单项提醒",
    "task.reminder_notifications_queued":"后台提醒已排队",
    "tool.task_proposed":"收到待办提议", "tool.task_created":"确认并创建待办",
    "tool.task_rejected":"拒绝待办提议", "tool.proposal_blocked":"拦截无效工具提议",
    "tool.task_permission_enabled":"开启待办提议权限", "tool.task_permission_disabled":"关闭待办提议权限",
    "tool.task_proposals_revoked":"撤销待审批提议",
  };
  records("#audit", audit.map((item) =>
    element("li", new Date(item.created_at).toLocaleString() + " · " + (names[item.event] || item.event))), "还没有操作记录。");
}
$("#privacy").onsubmit = (event) => {
  event.preventDefault();
  run(async () => { await api("privacy", "PUT", readForm(event.target)); await loadSystem(); notice("隐私设置已保存。"); });
};
async function loadExtensions() {
  const status = await api("status");
  const localReading = card("本机朗读", reading.supported
    ? "已完成的回复可使用设备提供的本地中文或英语语音朗读。"
    : "当前浏览器不支持本机朗读。");
  const localDictation = card("本机语音输入", dictation.supported
    ? "可选择普通话或英语进行设备端识别，结果留在草稿中。"
    : "当前浏览器未提供设备端语音识别，可以继续用文字输入。");
  const localVoice = card("本机连续语音", voice.supported
    ? "开启后可交替说话与收听，可随时打断或切回文字。"
    : "需要支持本机识别和朗读的浏览器，可继续用文字。");
  records("#extension-list", [localReading, localDictation, localVoice,
    ...status.extensions.map((item) => card(item.title, item.status + " · " + item.description)),
  ], "没有扩展。");
}

setTheme();
composerState();
void loadTaskPermission();
if (matchMedia("(max-width: 740px)").matches) $("#history").open = false;
run(async () => {
  const [status, history] = await Promise.all([api("status"), listConversations(), loadModels(), loadPersonality(), loadDueReminders()]);
  statusInfo(status);
  const previous = localStorage.getItem("eco-conversation");
  const first = history.find((item) => item.id === previous) || history[0];
  if (first && state.view === "chat" && !state.current && !state.turn && !state.switchingConversation) {
    await openConversation(first.id);
  }
});
