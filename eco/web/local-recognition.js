const ERRORS = {
  "not-allowed": "浏览器没有授权使用麦克风。允许后可以重试。",
  "audio-capture": "没有找到可用的麦克风。",
  "no-speech": "没有识别到语音，可以重试。",
  aborted: "语音输入已结束。",
};

export function localRecognition() {
  const Recognition = [window.SpeechRecognition, window.webkitSpeechRecognition].find(
    (candidate) => typeof candidate === "function" && typeof candidate.available === "function" &&
      "processLocally" in candidate.prototype,
  );
  if (!Recognition) return null;
  const options = (lang) => ({langs:[lang], processLocally:true});
  return {
    available: (lang) => Recognition.available(options(lang)),
    install: typeof Recognition.install === "function" ? (lang) => Recognition.install(options(lang)) : null,
    utterance(lang) {
      const recognition = new Recognition();
      recognition.processLocally = true;
      if (recognition.processLocally !== true) return null;
      recognition.lang = lang;
      recognition.continuous = false;
      recognition.interimResults = false;
      return recognition;
    },
  };
}

export function finalTranscript(event) {
  return Array.from(event.results).slice(event.resultIndex)
    .filter((result) => result.isFinal).map((result) => result[0]?.transcript?.trim()).filter(Boolean).join(" ");
}

export function recognitionError(code) {
  return ERRORS[code] || "本机语音输入失败，可以重试。";
}
