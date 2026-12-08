package com.shiye.reader;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.DownloadManager;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.webkit.CookieManager;
import android.webkit.DownloadListener;
import android.webkit.JavascriptInterface;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;

public class MainActivity extends Activity {
    private static final int CREAM = Color.rgb(246, 240, 228);
    private static final int PAPER = Color.rgb(255, 251, 243);
    private static final int INK = Color.rgb(48, 42, 36);
    private static final int MUTED = Color.rgb(122, 111, 98);
    private static final int ACCENT = Color.rgb(169, 78, 57);
    private static final int LINE = Color.rgb(222, 209, 190);
    private static final int REQ_FILE = 41;
    private static final int REQ_STORAGE = 42;

    private WebView webView;
    private TtsBridge ttsBridge;
    private ScrollView modePanel;
    private TextView statusView;
    private ProgressBar busyBar;
    private Button localButton;
    private Button connectButton;
    private Button pasteButton;
    private EditText urlInput;
    private SharedPreferences prefs;

    private boolean panelVisible = true;
    private boolean pageLoadFailed = false;
    private boolean serverReady = false;
    private boolean pythonFailed = false;
    private ValueCallback<Uri[]> filePathCallback;
    private String pendingDownloadUrl;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        prefs = getSharedPreferences("shiye", MODE_PRIVATE);
        configureWindow();
        buildUi();
        startPythonServer();
    }

    private void configureWindow() {
        getWindow().setStatusBarColor(CREAM);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            getWindow().setNavigationBarColor(CREAM);
        }
        int flags = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            flags |= View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
        }
        getWindow().getDecorView().setSystemUiVisibility(flags);
        getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
    }

    private void buildUi() {
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(CREAM);

        webView = new WebView(this);
        webView.setBackgroundColor(CREAM);
        webView.setVisibility(View.GONE);
        root.addView(webView, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
        ));
        configureWebView();

        modePanel = buildModePanel();
        root.addView(modePanel, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
        ));
        setContentView(root);
    }

    private void configureWebView() {
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setAllowFileAccess(true);
        settings.setAllowContentAccess(true);
        settings.setLoadsImagesAutomatically(true);
        settings.setUseWideViewPort(true);
        settings.setLoadWithOverviewMode(false);
        settings.setSupportZoom(false);
        settings.setBuiltInZoomControls(false);
        settings.setDisplayZoomControls(false);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setJavaScriptCanOpenWindowsAutomatically(false);
        settings.setSupportMultipleWindows(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        settings.setUserAgentString(settings.getUserAgentString() + " ShiyeAndroid/2.4");

        CookieManager.getInstance().setAcceptCookie(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(webView, true);
        webView.setLongClickable(true);
        webView.addJavascriptInterface(new AndroidBridge(), "ShiyeAndroid");
        ttsBridge = new TtsBridge(this, webView);
        webView.addJavascriptInterface(ttsBridge, "ShiyeTTS");

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                String url = request.getUrl().toString();
                if (url.startsWith("http://") || url.startsWith("https://")
                        || url.startsWith("blob:") || url.startsWith("about:")) {
                    return false;
                }
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
                } catch (Exception ignored) {
                    // Nothing else can open this scheme.
                }
                return true;
            }

            @Override
            public void onPageStarted(WebView view, String url, android.graphics.Bitmap favicon) {
                pageLoadFailed = false;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                if (pageLoadFailed) {
                    setBusy(false);
                    return;
                }
                panelVisible = false;
                modePanel.setVisibility(View.GONE);
                webView.setVisibility(View.VISIBLE);
                setBusy(false);
                webView.evaluateJavascript(
                        "document.documentElement.classList.add('android-app');", null
                );
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request,
                                        WebResourceError error) {
                if (request.isForMainFrame()) {
                    pageLoadFailed = true;
                    String detail = error == null ? "" : error.getDescription().toString();
                    runOnUiThread(() -> {
                        setBusy(false);
                        if (panelVisible) {
                            setStatus("页面打不开：" + detail, true);
                        } else {
                            toast("页面加载失败，按返回键可以回到模式选择");
                        }
                    });
                }
            }
        });

        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView view,
                                             ValueCallback<Uri[]> callback,
                                             FileChooserParams params) {
                if (filePathCallback != null) {
                    filePathCallback.onReceiveValue(null);
                }
                filePathCallback = callback;
                Intent intent = new Intent(Intent.ACTION_GET_CONTENT);
                intent.addCategory(Intent.CATEGORY_OPENABLE);
                intent.setType("*/*");
                intent.putExtra(
                        Intent.EXTRA_ALLOW_MULTIPLE,
                        params != null
                                && params.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE
                );
                try {
                    startActivityForResult(
                            Intent.createChooser(intent, "选择要导入的文件"), REQ_FILE
                    );
                } catch (Exception exc) {
                    filePathCallback = null;
                    callback.onReceiveValue(null);
                    toast("没有找到文件选择器");
                }
                return true;
            }

            @Override
            public boolean onConsoleMessage(android.webkit.ConsoleMessage message) {
                return true;
            }
        });

        webView.setDownloadListener(new DownloadListener() {
            @Override
            public void onDownloadStart(String url, String userAgent, String contentDisposition,
                                        String mimeType, long contentLength) {
                if (!url.startsWith("http://") && !url.startsWith("https://")) {
                    toast("这种下载需要电脑版完成");
                    return;
                }
                if (Build.VERSION.SDK_INT <= Build.VERSION_CODES.P
                        && checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE)
                        != PackageManager.PERMISSION_GRANTED) {
                    pendingDownloadUrl = url;
                    requestPermissions(
                            new String[]{Manifest.permission.WRITE_EXTERNAL_STORAGE},
                            REQ_STORAGE
                    );
                    return;
                }
                enqueueDownload(url);
            }
        });
    }

    private ScrollView buildModePanel() {
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        GradientDrawable background = new GradientDrawable(
                GradientDrawable.Orientation.TOP_BOTTOM,
                new int[]{Color.rgb(252, 247, 238), Color.rgb(241, 231, 216)}
        );
        scroll.setBackground(background);

        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setPadding(dp(28), dp(34), dp(28), dp(26));
        scroll.addView(panel, new ScrollView.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
        ));

        TextView eyebrow = textView("本 地 阅 读 器", 11, ACCENT, Typeface.BOLD);
        eyebrow.setLetterSpacing(0.18f);
        panel.addView(eyebrow);

        TextView title = textView("拾页", 42, INK, Typeface.BOLD);
        title.setTypeface(Typeface.create(Typeface.SERIF, Typeface.BOLD));
        LinearLayout.LayoutParams titleLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
        );
        titleLp.topMargin = dp(8);
        panel.addView(title, titleLp);

        TextView subtitle = textView("把网页和小说，安静地读完。", 15, MUTED, Typeface.NORMAL);
        LinearLayout.LayoutParams subtitleLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
        );
        subtitleLp.topMargin = dp(4);
        panel.addView(subtitle, subtitleLp);

        View accentLine = new View(this);
        accentLine.setBackgroundColor(ACCENT);
        LinearLayout.LayoutParams lineLp = new LinearLayout.LayoutParams(dp(36), dp(3));
        lineLp.topMargin = dp(22);
        panel.addView(accentLine, lineLp);

        addSection(panel, "本机离线", "所有书、图片、字体和进度都保存在这台手机里，不需要电脑。", 28);
        localButton = actionButton("打开本机书架", true);
        localButton.setOnClickListener(v -> openLocalMode());
        panel.addView(localButton);

        addSection(
                panel,
                "连接电脑",
                "在电脑上打开拾页 → 书架 → 氛围 → 手机阅读，复制链接。"
                        + "连接时会先把电脑上的书和阅读进度同步到手机，"
                        + "再把手机上更新的进度回传电脑。",
                30
        );

        LinearLayout urlRow = new LinearLayout(this);
        urlRow.setOrientation(LinearLayout.HORIZONTAL);
        urlRow.setGravity(Gravity.CENTER_VERTICAL);

        urlInput = new EditText(this);
        urlInput.setSingleLine(true);
        urlInput.setTextSize(13.5f);
        urlInput.setTextColor(INK);
        urlInput.setHintTextColor(Color.rgb(156, 143, 127));
        urlInput.setHint("http://192.168.1.5:8765/?t=…");
        urlInput.setInputType(
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI
        );
        urlInput.setImeOptions(EditorInfo.IME_ACTION_GO);
        urlInput.setPadding(dp(14), 0, dp(14), 0);
        urlInput.setBackground(rounded(PAPER, dp(12), LINE, dp(1)));
        urlInput.setText(prefs.getString("pc_url", ""));
        urlInput.setSelection(urlInput.getText().length());
        urlInput.setOnEditorActionListener((v, actionId, event) -> {
            if (actionId == EditorInfo.IME_ACTION_GO) {
                connectPc();
                return true;
            }
            return false;
        });
        LinearLayout.LayoutParams inputLp = new LinearLayout.LayoutParams(
                0, dp(50), 1f
        );
        urlRow.addView(urlInput, inputLp);

        pasteButton = actionButton("粘贴", false);
        LinearLayout.LayoutParams pasteLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, dp(50)
        );
        pasteLp.leftMargin = dp(8);
        pasteButton.setLayoutParams(pasteLp);
        pasteButton.setTextSize(14);
        pasteButton.setPadding(dp(16), 0, dp(16), 0);
        pasteButton.setOnClickListener(v -> pasteClipboard());
        urlRow.addView(pasteButton);
        panel.addView(urlRow);

        connectButton = actionButton("连接并同步", true);
        connectButton.setOnClickListener(v -> connectPc());
        panel.addView(connectButton);

        statusView = textView("本地阅读器启动中…", 13, MUTED, Typeface.NORMAL);
        LinearLayout.LayoutParams statusLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
        );
        statusLp.topMargin = dp(18);
        panel.addView(statusView, statusLp);

        busyBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        busyBar.setIndeterminate(true);
        busyBar.setVisibility(View.GONE);
        if (busyBar.getIndeterminateDrawable() != null) {
            busyBar.getIndeterminateDrawable().setColorFilter(
                    ACCENT, android.graphics.PorterDuff.Mode.SRC_IN
            );
        }
        LinearLayout.LayoutParams busyLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(3)
        );
        busyLp.topMargin = dp(10);
        panel.addView(busyBar, busyLp);

        TextView footNote = textView(
                "阅读时按手机返回键，可回到这里切换本机或电脑。\n"
                        + "电脑和手机需要连接同一个 Wi-Fi。",
                12,
                MUTED,
                Typeface.NORMAL
        );
        footNote.setLineSpacing(0, 1.5f);
        LinearLayout.LayoutParams footLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
        );
        footLp.topMargin = dp(26);
        panel.addView(footNote, footLp);

        TextView version = textView("拾页 2.5.0 · 离线优先", 11, Color.rgb(151, 137, 120),
                Typeface.NORMAL);
        LinearLayout.LayoutParams versionLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
        );
        versionLp.topMargin = dp(18);
        panel.addView(version, versionLp);
        return scroll;
    }

    private void addSection(LinearLayout panel, String label, String body, int topMargin) {
        TextView section = textView(label, 12, ACCENT, Typeface.BOLD);
        section.setLetterSpacing(0.08f);
        LinearLayout.LayoutParams sectionLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
        );
        sectionLp.topMargin = dp(topMargin);
        panel.addView(section, sectionLp);

        TextView description = textView(body, 13, MUTED, Typeface.NORMAL);
        description.setLineSpacing(0, 1.45f);
        LinearLayout.LayoutParams bodyLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
        );
        bodyLp.topMargin = dp(7);
        panel.addView(description, bodyLp);
    }

    private TextView textView(String text, float size, int color, int style) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextSize(size);
        view.setTextColor(color);
        view.setTypeface(Typeface.DEFAULT, style);
        view.setLineSpacing(0, 1.25f);
        return view;
    }

    private Button actionButton(String text, boolean primary) {
        Button button = new Button(this);
        button.setText(text);
        button.setTextSize(16);
        button.setTextColor(primary ? Color.WHITE : INK);
        button.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        button.setAllCaps(false);
        button.setMinWidth(0);
        button.setMinHeight(0);
        button.setMinimumWidth(0);
        button.setMinimumHeight(0);
        button.setPadding(dp(18), 0, dp(18), 0);
        button.setBackground(rounded(
                primary ? ACCENT : PAPER,
                dp(14),
                primary ? ACCENT : LINE,
                dp(1)
        ));
        button.setStateListAnimator(null);
        button.setElevation(0);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(52)
        );
        lp.topMargin = dp(12);
        button.setLayoutParams(lp);
        return button;
    }

    private GradientDrawable rounded(int fill, int radius, int stroke, int strokeWidth) {
        GradientDrawable drawable = new GradientDrawable();
        drawable.setColor(fill);
        drawable.setCornerRadius(radius);
        if (strokeWidth > 0) {
            drawable.setStroke(strokeWidth, stroke);
        }
        return drawable;
    }

    private int dp(float value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private void startPythonServer() {
        new Thread(() -> {
            String error = null;
            try {
                File staticDir = new File(getFilesDir(), "static");
                File dataDir = new File(getFilesDir(), "data");
                if (!dataDir.exists() && !dataDir.mkdirs()) {
                    throw new IOException("cannot create " + dataDir);
                }
                copyAssetDir("static", staticDir);
                if (!Python.isStarted()) {
                    Python.start(new AndroidPlatform(getApplicationContext()));
                }
                Python.getInstance()
                        .getModule("android_boot")
                        .callAttr(
                                "start",
                                dataDir.getAbsolutePath(),
                                staticDir.getAbsolutePath()
                        );
            } catch (Throwable exc) {
                android.util.Log.e("ShiyeBoot", "Python server failed to start", exc);
                error = exc.getMessage() == null ? exc.toString() : exc.getMessage();
            }
            final String failure = error;
            runOnUiThread(() -> {
                if (failure == null) {
                    setStatus("本地阅读器已就绪。选择本机，或连接电脑同步。", false);
                } else {
                    pythonFailed = true;
                    setStatus("本地阅读器启动失败：" + failure, true);
                    setBusy(false);
                }
            });
        }, "shiye-python-start").start();
    }

    private void copyAssetDir(String assetPath, File target) throws IOException {
        String[] children = getAssets().list(assetPath);
        if (children == null || children.length == 0) {
            copyAssetFile(assetPath, target);
            return;
        }
        if (!target.exists() && !target.mkdirs()) {
            throw new IOException("cannot create " + target);
        }
        for (String child : children) {
            copyAssetDir(assetPath + "/" + child, new File(target, child));
        }
    }

    private void copyAssetFile(String assetPath, File target) throws IOException {
        File parent = target.getParentFile();
        if (parent != null && !parent.exists() && !parent.mkdirs()) {
            throw new IOException("cannot create " + parent);
        }
        try (InputStream in = getAssets().open(assetPath);
             FileOutputStream out = new FileOutputStream(target)) {
            byte[] buffer = new byte[32 * 1024];
            int read;
            while ((read = in.read(buffer)) > 0) {
                out.write(buffer, 0, read);
            }
        }
    }

    private void openLocalMode() {
        if (pythonFailed) {
            setStatus("本地阅读器没有启动成功，请重新打开应用。", true);
            return;
        }
        hideKeyboard();
        setBusy(true);
        setStatus("正在打开本机书架…", false);
        ensureServerReady(
                () -> {
                    pageLoadFailed = false;
                    webView.setVisibility(View.VISIBLE);
                    webView.loadUrl(SyncClient.LOCAL_BASE + "/");
                },
                () -> setStatus("本地阅读器没有启动成功。", true)
        );
    }

    private void connectPc() {
        String raw = urlInput.getText().toString().trim();
        String url;
        try {
            url = SyncClient.normalize(raw);
        } catch (Exception exc) {
            setStatus(exc.getMessage(), true);
            return;
        }
        prefs.edit().putString("pc_url", url).apply();
        hideKeyboard();
        if (pythonFailed) {
            askOpenWithoutSync(url, "本地同步服务没有启动，书和进度无法保存到手机。");
            return;
        }
        setBusy(true);
        setStatus("正在准备本地同步…", false);
        ensureServerReady(
                () -> startPcSync(url),
                () -> askOpenWithoutSync(
                        url,
                        "本地同步服务没有启动，书和进度无法保存到手机。"
                )
        );
    }

    private void startPcSync(String url) {
        setBusy(true);
        setStatus("正在同步电脑书架…", false);
        SyncClient.sync(this, url, new SyncClient.Callback() {
            @Override
            public void onStatus(String message) {
                runOnUiThread(() -> setStatus(message, false));
            }

            @Override
            public void onDone(SyncClient.Result result) {
                runOnUiThread(() -> {
                    setStatus(result.message(), result.errors > 0);
                    toast(result.message());
                    loadPc(url);
                });
            }

            @Override
            public void onError(String message) {
                runOnUiThread(() -> {
                    setBusy(false);
                    setStatus("同步没有完成：" + message, true);
                    new AlertDialog.Builder(MainActivity.this)
                            .setTitle("同步没有完成")
                            .setMessage(message + "\n\n仍要打开电脑书架吗？")
                            .setPositiveButton("仍然打开", (dialog, which) -> loadPc(url))
                            .setNegativeButton("取消", null)
                            .show();
                });
            }
        });
    }

    private void loadPc(String url) {
        pageLoadFailed = false;
        webView.setVisibility(View.VISIBLE);
        setBusy(true);
        setStatus("正在打开电脑书架…", false);
        webView.loadUrl(url);
    }

    private void askOpenWithoutSync(String url, String reason) {
        setBusy(false);
        new AlertDialog.Builder(this)
                .setTitle("无法同步")
                .setMessage(reason + "\n\n仍要打开电脑书架吗？")
                .setPositiveButton("仍然打开", (dialog, which) -> loadPc(url))
                .setNegativeButton("取消", null)
                .show();
    }

    private void ensureServerReady(Runnable onReady, Runnable onFailure) {
        if (serverReady) {
            onReady.run();
            return;
        }
        new Thread(() -> {
            for (int i = 0; i < 60; i++) {
                if (localHealth()) {
                    runOnUiThread(() -> {
                        serverReady = true;
                        setBusy(false);
                        onReady.run();
                    });
                    return;
                }
                try {
                    Thread.sleep(500);
                } catch (InterruptedException exc) {
                    Thread.currentThread().interrupt();
                    break;
                }
            }
            runOnUiThread(() -> {
                setBusy(false);
                onFailure.run();
            });
        }, "shiye-health").start();
    }

    private boolean localHealth() {
        HttpURLConnection conn = null;
        try {
            conn = (HttpURLConnection) new URL(
                    SyncClient.LOCAL_BASE + "/api/health"
            ).openConnection();
            conn.setConnectTimeout(800);
            conn.setReadTimeout(800);
            conn.setRequestMethod("GET");
            int code = conn.getResponseCode();
            return code >= 200 && code < 300;
        } catch (Exception ignored) {
            return false;
        } finally {
            if (conn != null) {
                conn.disconnect();
            }
        }
    }

    private void pasteClipboard() {
        ClipboardManager manager =
                (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
        if (manager == null || manager.getPrimaryClip() == null
                || manager.getPrimaryClip().getItemCount() == 0) {
            toast("剪贴板里没有文字");
            return;
        }
        CharSequence value = manager.getPrimaryClip()
                .getItemAt(0)
                .coerceToText(this);
        if (value == null || value.length() == 0) {
            toast("剪贴板里没有文字");
            return;
        }
        urlInput.setText(value.toString().trim());
        urlInput.setSelection(urlInput.getText().length());
    }

    private void hideKeyboard() {
        InputMethodManager manager =
                (InputMethodManager) getSystemService(Context.INPUT_METHOD_SERVICE);
        if (manager != null) {
            manager.hideSoftInputFromWindow(urlInput.getWindowToken(), 0);
        }
        urlInput.clearFocus();
    }

    private void setStatus(String message, boolean error) {
        if (statusView == null) {
            return;
        }
        statusView.setText(message);
        statusView.setTextColor(error ? ACCENT : MUTED);
    }

    private void setBusy(boolean busy) {
        if (busyBar != null) {
            busyBar.setVisibility(busy ? View.VISIBLE : View.GONE);
        }
        if (localButton != null) {
            localButton.setEnabled(!busy && !pythonFailed);
        }
        if (connectButton != null) {
            connectButton.setEnabled(!busy);
        }
        if (pasteButton != null) {
            pasteButton.setEnabled(!busy);
        }
        if (urlInput != null) {
            urlInput.setEnabled(!busy);
        }
    }

    private void showModePanel() {
        panelVisible = true;
        modePanel.setVisibility(View.VISIBLE);
        webView.setVisibility(View.GONE);
        setBusy(false);
        setStatus("已回到模式选择。", false);
    }

    private void toast(String message) {
        Toast.makeText(this, message, Toast.LENGTH_SHORT).show();
    }

    private void enqueueDownload(String url) {
        try {
            String filename = URLUtil.guessFileName(url, null, null);
            if (filename == null || filename.trim().isEmpty()) {
                filename = "shiye-download";
            }
            DownloadManager.Request request = new DownloadManager.Request(Uri.parse(url));
            request.setTitle(filename);
            request.setDescription("拾页下载");
            request.setNotificationVisibility(
                    DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED
            );
            request.setDestinationInExternalPublicDir(
                    Environment.DIRECTORY_DOWNLOADS, "拾页/" + filename
            );
            String cookie = CookieManager.getInstance().getCookie(url);
            if (cookie != null && !cookie.isEmpty()) {
                request.addRequestHeader("Cookie", cookie);
            }
            DownloadManager manager =
                    (DownloadManager) getSystemService(Context.DOWNLOAD_SERVICE);
            if (manager == null) {
                toast("系统下载服务不可用");
                return;
            }
            manager.enqueue(request);
            toast("已开始下载到「下载/拾页」");
        } catch (Exception exc) {
            toast("下载失败：" + exc.getMessage());
        }
    }

    @Override
    public void onBackPressed() {
        if (panelVisible) {
            super.onBackPressed();
            return;
        }
        if (webView.canGoBack()) {
            webView.goBack();
        } else {
            showModePanel();
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != REQ_FILE) {
            return;
        }
        if (filePathCallback == null) {
            return;
        }
        Uri[] results = null;
        if (resultCode == RESULT_OK && data != null) {
            ClipData clip = data.getClipData();
            if (clip != null) {
                results = new Uri[clip.getItemCount()];
                for (int i = 0; i < clip.getItemCount(); i++) {
                    results[i] = clip.getItemAt(i).getUri();
                }
            } else if (data.getData() != null) {
                results = new Uri[]{data.getData()};
            }
        }
        filePathCallback.onReceiveValue(results);
        filePathCallback = null;
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions,
                                           int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQ_STORAGE && pendingDownloadUrl != null) {
            String url = pendingDownloadUrl;
            pendingDownloadUrl = null;
            if (grantResults.length > 0
                    && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
                enqueueDownload(url);
            } else {
                toast("没有存储权限，无法保存下载文件");
            }
        }
    }

    @Override
    protected void onPause() {
        if (webView != null) {
            webView.onPause();
        }
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (webView != null) {
            webView.onResume();
        }
    }

    @Override
    protected void onDestroy() {
        if (ttsBridge != null) {
            ttsBridge.release();
            ttsBridge = null;
        }
        if (webView != null) {
            webView.loadUrl("about:blank");
            webView.destroy();
            webView = null;
        }
        if (isFinishing()) {
            try {
                if (Python.isStarted()) {
                    Python.getInstance().getModule("android_boot").callAttr("stop");
                }
            } catch (Throwable ignored) {
                // The process is going away anyway.
            }
        }
        super.onDestroy();
    }

    private class AndroidBridge {
        @JavascriptInterface
        public String platform() {
            return "android";
        }

        @JavascriptInterface
        public void toast(String message) {
            runOnUiThread(() -> MainActivity.this.toast(message));
        }
    }
}
