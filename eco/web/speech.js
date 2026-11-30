export function createReadAloud(controls, reportError) {
  const synthesis = window.speechSynthesis;
  const supported = typeof synthesis?.getVoices === "function" &&
    typeof window.SpeechSynthesisUtterance === "function";
  const status = controls.querySelector("[role=status]");
  let active;

  function stop() {
    if (!active) return;
    active = null;
    controls.hidden = true;
    synthesis.cancel();
  }

  function playNext(session) {
    if (session !== active) return;
    const text = session.chunks[session.index++];
    if (!text) {
      active = null;
      controls.hidden = true;
      return;
    }
    const utterance = new window.SpeechSynthesisUtterance(text);
    session.utterance = utterance;
    utterance.voice = session.voice;
    utterance.lang = session.voice.lang;
    utterance.onstart = () => {
      if (session === active) status.textContent = "正在本机朗读";
    };
    utterance.onend = () => playNext(session);
    utterance.onerror = () => {
      if (session !== active) return;
      stop();
      reportError("本地语音播放失败。请检查设备语音设置后重试。");
    };
    try {
      synthesis.speak(utterance);
    } catch {
      utterance.onerror();
    }
  }

  function play(text) {
    stop();
    const language = /\p{Script=Han}/u.test(text) ? "zh" : "en";
    const voices = synthesis.getVoices().filter((voice) =>
      voice.localService === true && voice.lang.toLowerCase().split(/[-_]/)[0] === language);
    const voice = voices.find((item) => item.default) || voices[0];
    if (!voice) {
      reportError(language === "zh"
        ? "当前浏览器未提供本地中文语音。请检查设备是否已安装中文语音。"
        : "当前浏览器未提供本地英语语音。请检查设备是否已安装英语语音。");
      return;
    }
    // Keep utterances short for browser engines. Prefer whitespace or sentence punctuation.
    const chunks = (text.match(/[\s\S]{1,180}(?:\s|[。！？.!?])|[\s\S]{1,180}/gu) || [])
      .map((chunk) => chunk.trim()).filter(Boolean);
    if (!chunks.length) return;
    active = {voice, chunks, index: 0};
    status.textContent = "正在准备本地语音";
    controls.hidden = false;
    playNext(active);
  }

  controls.querySelector("button").onclick = stop;
  window.addEventListener("pagehide", stop);
  return {supported, play, stop};
}
