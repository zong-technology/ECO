import {createHologram} from "./hologram.js";
import {finalTranscript, localRecognition, recognitionError} from "./local-recognition.js";

const LISTEN_LIMIT_MS = 30_000;

export function createVoiceConversation(panel, toggle, {reading, beforeOpen, onClose, configureModel, submit}) {
  const input = localRecognition();
  const supported = Boolean(input && reading.supported);
  const hologram = createHologram(panel.querySelector(".voice-hologram"));

  const language = panel.querySelector("select");
  const status = panel.querySelector("[role=status]");
  const action = panel.querySelector("[data-voice-action]");
  const providerName = panel.querySelector("[data-voice-provider]");
  const disclosure = panel.querySelector("#voice-disclosure");
  const setup = panel.querySelector("#voice-model-setup");
  const exit = panel.querySelector("[data-voice-end]");
  let provider = null;
  let busy = false;
  let requiresReady = false;
  let revision = 0;
  let recording = null;
  let listeningTimer;
  let request;
  let opener;

  function readyToListen() {
    return Boolean(provider) && !busy && !document.hidden;
  }

  function display(message, label, handler, {locked = false, needsModel = false, phase = "idle"} = {}) {
    status.textContent = message;
    panel.dataset.voicePhase = phase;
    hologram.setPhase(phase);
    action.textContent = label || "";
    action.hidden = !handler;
    action.onclick = handler || null;
    requiresReady = needsModel;
    action.disabled = requiresReady && !readyToListen();
    language.disabled = locked;
  }

  function release() {
    revision += 1;
    const old = recording;
    recording = null;
    clearTimeout(listeningTimer);
    if (old) {
      try { old.abort(); } catch { /* Some browsers have already ended the capture. */ }
    }
    request?.abort();
    request = null;
    reading.stop();
  }

  function close() {
    if (panel.hidden) return;
    panel.hidden = true;
    panel.dataset.voicePhase = "idle";
    hologram.hide();
    toggle.setAttribute("aria-expanded", "false");
    toggle.disabled = busy;
    release();
    onClose();
  }

  function returnToChat() {
    close();
    if (opener?.getClientRects().length && !opener.disabled) opener.focus();
    else if (!toggle.disabled) toggle.focus();
  }

  function pause(reason = "") {
    if (panel.hidden) return;
    release();
    display("语音已暂停。" + reason, "继续语音", listen, {needsModel:true, phase:"paused"});
  }

  function checkLocalVoice() {
    if (reading.hasLocalVoice(language.value.split("-")[0])) return true;
    display("未找到所选语言的本地音源。可切换语言或用文字。", "重新检查", checkLanguage);
    return false;
  }

  async function checkLanguage() {
    const pending = ++revision;
    if (!supported) {
      display("当前浏览器不支持本机连续语音。仍可使用文字对话。", null, null, {locked:true});
      return;
    }
    if (!provider) {
      display("配置并授权聊天模型后，即可检查本机语音并开始对话。", null, null, {locked:true});
      return;
    }
    const lang = language.value;
    display("正在检查本地语音包。");
    let availability;
    try { availability = await input.available(lang); } catch { /* A browser can restrict this call. */ }
    if (revision !== pending) return;
    if (availability === "available") {
      if (checkLocalVoice()) display("已就绪。请明确开始语音对话。", "开始语音对话", listen, {needsModel:true});
    } else if (availability === "downloadable" && input.install) {
      display("请下载所选语言的本地语音包。", "下载语音包", () => downloadLanguage(lang));
    } else {
      const message = availability === "unavailable" ? "所选语言无法本机识别。可以切换语言或用文字。"
        : "本地语音包尚未就绪。";
      display(message, "重新检查", checkLanguage);
    }
  }

  async function downloadLanguage(lang) {
    const pending = ++revision;
    display("正在下载本地语音包。", null, null, {locked:true});
    let installed;
    try { installed = await input.install(lang); } catch { /* The user can retry. */ }
    if (revision !== pending) return;
    if (installed) await checkLanguage();
    else display("本地语音包下载失败。", "重新检查", checkLanguage);
  }

  async function answer(text, session) {
    const controller = new AbortController();
    request = controller;
    display("正在生成回复", "打断回复", () => pause(), {locked:true, phase:"thinking"});
    let reply;
    try { reply = await submit(text, controller); } catch { /* Leave the text composer available. */ }
    if (revision !== session) return;
    request = null;
    if (!reply) { pause("可继续语音，或查看对话中的提示。"); return; }
    display("正在准备本机朗读。", "打断回复", () => pause(), {locked:true, phase:"thinking"});
    reading.play(reply, {
      onStart: () => {
        if (revision === session) display("正在本机朗读", "打断回复", () => pause(), {locked:true, phase:"speaking"});
      },
      onComplete: () => { if (revision === session) listen(); },
      onError: (message) => { if (revision === session) pause(message); },
    });
  }

  function listen() {
    if (!readyToListen() || panel.hidden || !checkLocalVoice()) return;
    let recognition;
    try { recognition = input.utterance(language.value); }
    catch { pause("无法准备本机识别。"); return; }
    if (!recognition) { pause("无法启用本机识别。"); return; }
    const session = ++revision;
    recording = recognition;
    let transcript = "";
    recognition.onstart = () => {
      if (recording === recognition) display("正在听你说话", "暂停语音", () => pause(), {locked:true, phase:"listening"});
    };
    recognition.onresult = (event) => {
      if (recording !== recognition) return;
      const text = finalTranscript(event);
      if (!text) return;
      transcript = [transcript, text].filter(Boolean).join(" ");
      if (transcript.length > 16000) pause("识别的文字太长，请缩短后再试。");
    };
    recognition.onend = () => {
      if (recording !== recognition) return;
      recording = null;
      clearTimeout(listeningTimer);
      if (document.hidden) close();
      else if (transcript) void answer(transcript, session);
      else pause("没有识别到语音。");
    };
    recognition.onerror = ({error}) => {
      if (recording === recognition) pause(recognitionError(error));
    };
    display("正在等待麦克风启动。", "暂停语音", () => pause(), {locked:true, phase:"starting"});
    listeningTimer = setTimeout(() => pause("本次听取超时，请继续后再说。"), LISTEN_LIMIT_MS);
    try { recognition.start(); }
    catch (error) { recognition.onerror({error: error.name === "NotAllowedError" ? "not-allowed" : ""}); }
  }

  function update(nextProvider, nextBusy) {
    const changed = nextProvider?.id !== provider?.id;
    if (provider && changed) close();
    provider = nextProvider;
    busy = nextBusy;
    toggle.disabled = busy && panel.hidden;
    action.disabled = requiresReady && !readyToListen();
    if (setup === document.activeElement && provider) exit.focus();
    providerName.textContent = provider?.name || "";
    disclosure.hidden = !provider;
    setup.hidden = !supported || Boolean(provider);
    if (changed && !panel.hidden) void checkLanguage();
  }

  function open(source) {
    if (busy || !panel.hidden) return;
    opener = source;
    beforeOpen();
    panel.hidden = false;
    hologram.show();
    toggle.setAttribute("aria-expanded", "true");
    exit.focus();
    void checkLanguage();
  }
  toggle.hidden = false;
  toggle.onclick = () => open(toggle);
  exit.onclick = returnToChat;
  setup.onclick = configureModel;
  panel.addEventListener("keydown", (event) => {
    if (event.key === "Escape") returnToChat();
  });
  language.onchange = checkLanguage;
  window.addEventListener("pagehide", close);
  document.addEventListener("visibilitychange", () => { if (document.hidden) close(); });
  return {supported, close, open, update};
}
