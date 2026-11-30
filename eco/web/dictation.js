const ERROR_MESSAGES = {
  "not-allowed": "浏览器没有授权使用麦克风。允许后可以重试。",
  "audio-capture": "没有找到可用的麦克风。",
  "no-speech": "没有识别到语音，可以重试。",
  "aborted": "语音输入已结束。",
};

export function createDictation(panel, toggle, {beforeStart, appendText}) {
  const Recognition = [window.SpeechRecognition, window.webkitSpeechRecognition].find(
    (candidate) => typeof candidate === "function" && typeof candidate.available === "function" &&
      "processLocally" in candidate.prototype,
  );
  if (!Recognition) return {supported: false, close() {}};

  const language = panel.querySelector("select");
  const status = panel.querySelector("[role=status]");
  const action = panel.querySelector("button");
  let revision = 0;
  let active = null;

  function display(message, label, handler, lockLanguage = false) {
    status.textContent = message;
    action.hidden = !handler;
    action.textContent = label || "";
    action.onclick = handler || null;
    language.disabled = lockLanguage;
  }

  function close() {
    revision += 1;
    panel.hidden = true;
    toggle.setAttribute("aria-expanded", "false");
    toggle.textContent = "语音输入";
    const session = active;
    active = null;
    session?.recognition.abort();
  }

  function options() {
    return {langs: [language.value], processLocally: true};
  }

  function ready(message = "识别的文字会填入草稿，核对后可自行发送。") {
    display(message, "开始输入", start);
  }

  async function check() {
    const pending = ++revision;
    display("正在检查本地语音包。");
    let availability;
    try {
      availability = await Recognition.available(options());
    } catch {
      // Some browsers restrict the language-pack API even if its methods are exposed.
    }
    if (revision !== pending) return;

    switch (availability) {
      case "available":
        ready();
        break;
      case "downloadable":
        if (typeof Recognition.install === "function") {
          display("需要下载所选语言的本地语音包。", "下载语音包", download);
        } else {
          display("请在浏览器中安装所选语言的本地语音包。", "重新检查", check);
        }
        break;
      case "downloading":
        display("浏览器正在下载本地语音包。", "重新检查", check);
        break;
      case "unavailable":
        display("当前浏览器不支持所选语言的本机识别，可切换语言。");
        break;
      default:
        display("暂时无法检查本地语音包。", "重新检查", check);
    }
  }

  async function download() {
    const pending = ++revision;
    display("正在下载本地语音包。", null, null, true);
    let installed;
    try {
      installed = await Recognition.install(options());
    } catch {
      // Keep typed input available if the browser cannot download the pack.
    }
    if (revision !== pending) return;
    if (installed) await check();
    else display("本地语音包下载失败，可以重试。", "下载语音包", download);
  }

  function start() {
    let recognition;
    try {
      recognition = new Recognition();
      recognition.processLocally = true;
      if (recognition.processLocally !== true) {
        display("当前浏览器无法启用本机识别。");
        return;
      }
      recognition.lang = language.value;
      recognition.continuous = false;
      recognition.interimResults = false;
    } catch {
      ready("无法准备本地语音输入，可以重试。");
      return;
    }

    const session = {recognition, message: "没有识别到语音，可以重试。", finishing: false};
    const stop = () => {
      session.finishing = true;
      display("正在整理识别结果。", null, null, true);
      try {
        recognition.stop();
      } catch {
        active = null;
        recognition.abort();
        ready("无法完成语音输入，可以重试。");
      }
    };
    recognition.onstart = () => {
      if (active === session && !session.finishing) display("正在本机识别。", "停止输入", stop, true);
    };
    recognition.onresult = (event) => {
      if (active !== session) return;
      const text = Array.from(event.results).slice(event.resultIndex)
        .filter((result) => result.isFinal).map((result) => result[0]?.transcript?.trim()).filter(Boolean).join(" ");
      if (!text) return;
      session.message = appendText(text)
        ? "已填入草稿，核对后可自行发送。"
        : "识别文字超出了草稿长度上限。编辑草稿后可以重试。";
    };
    recognition.onend = () => {
      if (active !== session) return;
      active = null;
      ready(session.message);
    };
    recognition.onerror = ({error}) => {
      if (active !== session) return;
      active = null;
      if (error === "language-not-supported" || error === "service-not-allowed") {
        display("浏览器未能启动本地语音服务，请重新检查语言包与权限。", "重新检查", check);
      } else {
        ready(ERROR_MESSAGES[error] || "本机语音输入失败，可以重试。");
      }
    };

    beforeStart();
    active = session;
    display("正在等待麦克风启动。", "取消输入", close, true);
    try {
      recognition.start();
    } catch (error) {
      recognition.onerror({error: error.name === "NotAllowedError" ? "not-allowed" : ""});
    }
  }

  toggle.hidden = false;
  toggle.onclick = () => {
    if (!panel.hidden) close();
    else {
      panel.hidden = false;
      toggle.setAttribute("aria-expanded", "true");
      toggle.textContent = "关闭语音输入";
      check();
    }
  };
  language.onchange = check;
  window.addEventListener("pagehide", close);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) close();
  });
  return {supported: true, close};
}
