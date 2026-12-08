package com.shiye.reader;

import android.speech.tts.TextToSpeech;
import android.speech.tts.UtteranceProgressListener;
import android.speech.tts.Voice;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.Locale;
import java.util.Set;

/**
 * Small bridge between the reader's Web Speech calls and Android's native TTS
 * engine.  WebView does not implement speechSynthesis, so android-tts.js turns
 * this bridge into the browser API the reader already uses.
 */
public final class TtsBridge {
    private final MainActivity activity;
    private final WebView webView;
    private TextToSpeech tts;
    private volatile boolean ready;
    private String currentId;
    private String pausedId;
    private String pausedText;
    private String pausedLang = "zh-CN";
    private String pausedVoice = "";
    private float pausedRate = 1f;
    private boolean paused;

    TtsBridge(MainActivity activity, WebView webView) {
        this.activity = activity;
        this.webView = webView;
        init();
    }

    private void init() {
        tts = new TextToSpeech(activity, status -> {
            if (status != TextToSpeech.SUCCESS) {
                ready = false;
                return;
            }
            try {
                int result = tts.setLanguage(Locale.SIMPLIFIED_CHINESE);
                if (result == TextToSpeech.LANG_MISSING_DATA
                        || result == TextToSpeech.LANG_NOT_SUPPORTED) {
                    tts.setLanguage(Locale.getDefault());
                }
                tts.setSpeechRate(1f);
                tts.setPitch(1f);
                tts.setOnUtteranceProgressListener(new UtteranceProgressListener() {
                    @Override
                    public void onStart(String utteranceId) {
                        if (utteranceId != null && utteranceId.equals(currentId)) {
                            emit("onStart", utteranceId, null);
                        }
                    }

                    @Override
                    public void onDone(String utteranceId) {
                        if (utteranceId != null && utteranceId.equals(currentId)) {
                            currentId = null;
                            clearKeepAwake();
                            emit("onEnd", utteranceId, null);
                        }
                    }

                    @Override
                    public void onError(String utteranceId) {
                        if (utteranceId != null && utteranceId.equals(currentId)) {
                            currentId = null;
                            clearKeepAwake();
                            if (!paused) {
                                emit("onError", utteranceId, "朗读失败，请检查系统语音引擎");
                            }
                        }
                    }

                    @Override
                    public void onError(String utteranceId, int errorCode) {
                        onError(utteranceId);
                    }
                });
                ready = true;
            } catch (Exception exc) {
                ready = false;
            }
        });
    }

    @JavascriptInterface
    public boolean isAvailable() {
        return ready;
    }

    @JavascriptInterface
    public void speak(String id, String text, double rate, double pitch, String lang,
                      String voiceName) {
        activity.runOnUiThread(() -> speakInternal(id, text, rate, pitch, lang, voiceName));
    }

    private void speakInternal(String id, String text, double rate, double pitch, String lang,
                               String voiceName) {
        if (!ready || tts == null) {
            emit("onError", id, "系统语音引擎未就绪");
            return;
        }
        if (text == null || text.trim().isEmpty()) {
            emit("onEnd", id, null);
            return;
        }
        try {
            setLanguage(lang);
            Voice voice = findVoice(voiceName);
            if (voice != null) {
                tts.setVoice(voice);
            }
            tts.setSpeechRate(clamp((float) rate, 0.5f, 2.0f));
            tts.setPitch(clamp((float) pitch, 0.5f, 2.0f));
            paused = false;
            pausedId = id;
            pausedText = text;
            pausedLang = lang == null ? "zh-CN" : lang;
            pausedVoice = voiceName == null ? "" : voiceName;
            pausedRate = (float) rate;
            currentId = id;
            if (activity != null) {
                activity.getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
            }
            int result = tts.speak(
                    text, TextToSpeech.QUEUE_FLUSH, null, id
            );
            if (result == TextToSpeech.ERROR) {
                currentId = null;
                emit("onError", id, "无法播放朗读，请检查系统语音引擎");
            }
        } catch (Exception exc) {
            currentId = null;
            emit("onError", id, "朗读失败：" + exc.getMessage());
        }
    }

    private Voice findVoice(String name) {
        if (name == null || name.isEmpty() || tts == null) {
            return null;
        }
        try {
            Set<Voice> voices = tts.getVoices();
            if (voices == null) {
                return null;
            }
            for (Voice voice : voices) {
                if (voice != null && name.equals(voice.getName())) {
                    return voice;
                }
            }
        } catch (Exception ignored) {
            // Fall back to the engine's default voice.
        }
        return null;
    }

    private void setLanguage(String lang) {
        Locale locale = lang != null && lang.toLowerCase(Locale.ROOT).startsWith("zh")
                ? Locale.SIMPLIFIED_CHINESE
                : Locale.getDefault();
        int result = tts.setLanguage(locale);
        if (result == TextToSpeech.LANG_MISSING_DATA
                || result == TextToSpeech.LANG_NOT_SUPPORTED) {
            tts.setLanguage(Locale.getDefault());
        }
    }

    @JavascriptInterface
    public void stop() {
        activity.runOnUiThread(() -> {
            paused = false;
            currentId = null;
            pausedId = null;
            pausedText = null;
            clearKeepAwake();
            if (tts != null) {
                tts.stop();
            }
        });
    }

    @JavascriptInterface
    public void pause() {
        activity.runOnUiThread(() -> {
            if (!ready || currentId == null) {
                return;
            }
            paused = true;
            pausedId = currentId;
            currentId = null;
            clearKeepAwake();
            if (tts != null) {
                tts.stop();
            }
        });
    }

    private void clearKeepAwake() {
        try {
            if (activity != null) {
                activity.getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
            }
        } catch (Exception ignored) {
            // Activity may be finishing.
        }
    }

    @JavascriptInterface
    public void resume() {
        activity.runOnUiThread(() -> {
            if (!ready || !paused || pausedText == null || pausedId == null) {
                return;
            }
            String id = pausedId;
            String text = pausedText;
            String lang = pausedLang;
            String voice = pausedVoice;
            float rate = pausedRate;
            paused = false;
            speakInternal(id, text, rate, 1f, lang, voice);
        });
    }

    @JavascriptInterface
    public String voices() {
        JSONArray array = new JSONArray();
        try {
            if (tts != null) {
                Set<Voice> voices = tts.getVoices();
                if (voices != null) {
                    for (Voice voice : voices) {
                        if (voice == null) {
                            continue;
                        }
                        JSONObject item = new JSONObject();
                        item.put("name", voice.getName());
                        item.put("lang", voice.getLocale().toLanguageTag());
                        item.put("local", !voice.isNetworkConnectionRequired());
                        array.put(item);
                    }
                }
            }
        } catch (Exception ignored) {
            // Return whatever was collected.
        }
        return array.toString();
    }

    void release() {
        clearKeepAwake();
        if (tts != null) {
            try {
                tts.stop();
                tts.shutdown();
            } catch (Exception ignored) {
                // The process is going away.
            }
            tts = null;
        }
        ready = false;
    }

    private void emit(String method, String id, String message) {
        if (webView == null) {
            return;
        }
        String script;
        if (message == null) {
            script = "window.ShiyeTTSBridge&&ShiyeTTSBridge." + method
                    + "(" + JSONObject.quote(id) + ")";
        } else {
            script = "window.ShiyeTTSBridge&&ShiyeTTSBridge." + method
                    + "(" + JSONObject.quote(id) + "," + JSONObject.quote(message) + ")";
        }
        webView.post(() -> {
            try {
                webView.evaluateJavascript(script, null);
            } catch (Exception ignored) {
                // The page is going away.
            }
        });
    }

    private static float clamp(float value, float min, float max) {
        return Math.max(min, Math.min(max, value));
    }
}
