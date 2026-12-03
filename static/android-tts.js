/* Android WebView has no speechSynthesis.  Translate the Web Speech calls used
   by the reader into the native TextToSpeech bridge.  On desktop this script
   does nothing. */
(function () {
  const bridge = window.ShiyeTTS;
  if (!bridge) return;
  if (window.__shiyeTtsShim) return;
  window.__shiyeTtsShim = true;

  let sequence = 0;
  const pending = new Map();

  class SpeechSynthesisVoice {
    constructor(name, lang, localService) {
      this.name = name || '';
      this.lang = lang || '';
      this.localService = Boolean(localService);
      this.default = false;
      this.voiceURI = this.name;
    }
  }

  class SpeechSynthesisUtterance {
    constructor(text) {
      this.text = text == null ? '' : String(text);
      this.lang = 'zh-CN';
      this.rate = 1;
      this.pitch = 1;
      this.volume = 1;
      this.voice = null;
      this.onstart = null;
      this.onend = null;
      this.onerror = null;
      this.onpause = null;
      this.onresume = null;
      this.onboundary = null;
    }
  }

  function finish(id) {
    pending.delete(id);
    synth.speaking = pending.size > 0;
    synth.pending = false;
    if (!pending.size) synth.paused = false;
  }

  function fireError(utterance, code, message) {
    if (utterance && typeof utterance.onerror === 'function') {
      utterance.onerror({
        error: code || 'synthesis-failed',
        message: message || 'native speech failed',
        utterance
      });
    }
  }

  const synth = {
    speaking: false,
    pending: false,
    paused: false,
    onvoiceschanged: null,

    getVoices() {
      try {
        const list = JSON.parse(bridge.voices() || '[]');
        return list.map((voice) => new SpeechSynthesisVoice(
          voice.name, voice.lang, voice.local
        ));
      } catch (error) {
        return [];
      }
    },

    speak(utterance) {
      if (!utterance || !utterance.text) return;
      if (typeof bridge.isAvailable === 'function' && !bridge.isAvailable()) {
        fireError(utterance, 'synthesis-unavailable', '系统语音引擎不可用');
        return;
      }
      const id = `shiye_${++sequence}`;
      pending.set(id, utterance);
      synth.speaking = true;
      synth.pending = true;
      const lang = utterance.voice && utterance.voice.lang
        ? utterance.voice.lang
        : (utterance.lang || 'zh-CN');
      try {
        bridge.speak(
          id,
          utterance.text,
          Number(utterance.rate) || 1,
          Number(utterance.pitch) || 1,
          lang,
          utterance.voice && utterance.voice.name ? utterance.voice.name : ''
        );
      } catch (error) {
        finish(id);
        fireError(utterance, 'synthesis-failed', error && error.message);
      }
    },

    cancel() {
      pending.clear();
      synth.speaking = false;
      synth.pending = false;
      synth.paused = false;
      try {
        bridge.stop();
      } catch (error) {
        // ignore
      }
    },

    pause() {
      if (!synth.speaking) return;
      synth.paused = true;
      try {
        bridge.pause();
      } catch (error) {
        synth.paused = false;
      }
    },

    resume() {
      if (!synth.paused) return;
      synth.paused = false;
      try {
        bridge.resume();
      } catch (error) {
        synth.paused = true;
      }
    }
  };

  window.ShiyeTTSBridge = {
    onStart(id) {
      const utterance = pending.get(id);
      if (utterance && typeof utterance.onstart === 'function') {
        utterance.onstart({ type: 'start', utterance });
      }
    },

    onEnd(id) {
      const utterance = pending.get(id);
      if (!utterance) return;
      finish(id);
      if (typeof utterance.onend === 'function') {
        utterance.onend({ type: 'end', utterance });
      }
    },

    onError(id, message) {
      const utterance = pending.get(id);
      if (!utterance) return;
      finish(id);
      fireError(utterance, message);
    }
  };

  window.SpeechSynthesisVoice = SpeechSynthesisVoice;
  window.SpeechSynthesisUtterance = SpeechSynthesisUtterance;
  Object.defineProperty(window, 'speechSynthesis', {
    value: synth,
    configurable: true
  });
})();
