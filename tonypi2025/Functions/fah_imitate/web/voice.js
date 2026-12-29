"use strict";

// 一份本地音轨，按文字查起点和时长。语音切换和排队不影响游戏心跳。
const gameVoice = (() => {
  let context, output, clips, generation = 0, nextTime = 0;
  const sources = new Set();

  async function prepare() {
    const [index, audio] = await Promise.all([fetch("/speech.json"), fetch("/speech.mp3")]);
    if (!index.ok || !audio.ok) throw new Error("本地语音文件加载失败");
    return {cues:await index.json(), buffer:await context.decodeAudioData(await audio.arrayBuffer())};
  }

  function unlock() {
    // 在点击开始或取消静音时调用，符合浏览器的音频播放限制。
    try {
      if (!context) {
        const Audio = window.AudioContext || window.webkitAudioContext;
        context = new Audio();
        output = context.createGain();
        output.gain.value = 1.5;
        output.connect(context.destination);
      }
      context.resume().catch(() => {});
      clips ||= prepare().catch(() => { clips = null; return null; });
    } catch {
      clips = null;
    }
  }

  function stop() {
    generation++;
    nextTime = 0;
    for (const item of sources) item.stop();
    sources.clear();
    window.speechSynthesis?.cancel();
  }

  function fallback(lines) {
    const synth = window.speechSynthesis;
    const voice = synth?.getVoices().find(v => v.localService && /^zh/i.test(v.lang));
    if (!voice) return;
    const text = new SpeechSynthesisUtterance(lines.join("，"));
    text.lang = voice.lang;
    text.voice = voice;
    synth.speak(text);
  }

  async function play(...lines) {
    const token = generation;
    const data = await clips;
    if (generation !== token || document.hidden) return;
    if (!data || context.state !== "running" || lines.some(line => !data.cues[line])) {
      fallback(lines);
      return;
    }
    // 孩子很快完成动作时，让短提示说完再报分，避免两段语音重叠。
    for (const line of lines) {
      const [offset, duration] = data.cues[line];
      const source = context.createBufferSource();
      source.buffer = data.buffer;
      source.connect(output);
      source.onended = () => sources.delete(source);
      const start = Math.max(context.currentTime, nextTime);
      source.start(start, offset, duration);
      sources.add(source);
      nextTime = start + duration + .065;
    }
  }

  return {unlock, play, stop};
})();
