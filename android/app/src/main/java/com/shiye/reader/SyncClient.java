package com.shiye.reader;

import android.content.Context;
import android.net.Uri;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;

/**
 * Pulls the desktop library into the phone's local library, and pushes newer
 * offline progress back to the desktop.  All transfers are plain HTTP on the
 * LAN, matching the reader's existing phone-reading link.
 */
public final class SyncClient {
    public static final String LOCAL_BASE = "http://127.0.0.1:8765";
    private static final long MAX_DOWNLOAD_BYTES = 300L * 1024 * 1024;

    private SyncClient() {
    }

    public interface Callback {
        void onStatus(String message);

        void onDone(Result result);

        void onError(String message);
    }

    public static final class Result {
        public int downloaded;
        public int contentUpdated;
        public int progressFromPc;
        public int progressToPc;
        public int errors;

        public String message() {
            StringBuilder text = new StringBuilder("同步完成");
            if (downloaded > 0) {
                text.append("，新增 ").append(downloaded).append(" 本");
            }
            if (contentUpdated > 0) {
                text.append("，更新 ").append(contentUpdated).append(" 本");
            }
            if (progressFromPc > 0) {
                text.append("，拉取进度 ").append(progressFromPc).append(" 本");
            }
            if (progressToPc > 0) {
                text.append("，回传进度 ").append(progressToPc).append(" 本");
            }
            if (downloaded == 0 && contentUpdated == 0
                    && progressFromPc == 0 && progressToPc == 0) {
                text.append("，书架和进度已是最新");
            }
            if (errors > 0) {
                text.append("，").append(errors).append(" 本失败");
            }
            return text.toString();
        }
    }

    public static void sync(Context context, String rawPcUrl, Callback callback) {
        Thread thread = new Thread(() -> {
            try {
                run(context.getApplicationContext(), rawPcUrl, callback);
            } catch (Exception exc) {
                callback.onError(describe(exc));
            }
        }, "shiye-sync");
        thread.setDaemon(true);
        thread.start();
    }

    private static void run(Context context, String rawPcUrl, Callback callback)
            throws Exception {
        String pcUrl = normalize(rawPcUrl);
        URL parsed = new URL(pcUrl);
        String base = parsed.getProtocol() + "://" + parsed.getAuthority();
        String token = Uri.parse(pcUrl).getQueryParameter("t");
        String tokenQuery = "";
        if (token != null && !token.isEmpty()) {
            tokenQuery = "?t=" + URLEncoder.encode(token, "UTF-8");
        }

        callback.onStatus("正在读取电脑书架…");
        JSONObject manifest = new JSONObject(getText(base + "/api/sync/manifest" + tokenQuery));
        JSONArray pcBooks = manifest.optJSONArray("books");
        if (pcBooks == null) {
            throw new IOException("电脑书架返回格式不正确");
        }

        Map<String, JSONObject> localBooks = readLocalLibrary(context);
        Result result = new Result();

        for (int i = 0; i < pcBooks.length(); i++) {
            JSONObject pcBook = pcBooks.optJSONObject(i);
            if (pcBook == null) {
                continue;
            }
            String id = pcBook.optString("id", "");
            String title = pcBook.optString("title", "未命名");
            if (id.isEmpty()) {
                continue;
            }
            JSONObject localBook = localBooks.get(id);
            try {
                if (localBook == null || contentChanged(pcBook, localBook)) {
                    callback.onStatus(
                            (localBook == null ? "正在同步《" : "正在更新《")
                                    + title + "》…"
                    );
                    File temp = File.createTempFile("shiye-sync-", ".zip", context.getCacheDir());
                    try {
                        download(base + "/api/sync/book/" + id + tokenQuery, temp);
                        postFile(LOCAL_BASE + "/api/sync/import", temp);
                    } finally {
                        //noinspection ResultOfMethodCallIgnored
                        temp.delete();
                    }
                    if (localBook == null) {
                        result.downloaded++;
                    } else {
                        result.contentUpdated++;
                    }
                    continue;
                }

                long pcTs = timestamp(pcBook);
                long localTs = timestamp(localBook);
                if (pcTs > localTs) {
                    JSONObject progress = pcBook.optJSONObject("progress");
                    if (progress == null) {
                        progress = new JSONObject();
                    }
                    postLocalProgress(id, progress, pcTs);
                    result.progressFromPc++;
                } else if (localTs > pcTs) {
                    JSONObject progress = localBook.optJSONObject("progress");
                    if (progress == null) {
                        progress = new JSONObject();
                    }
                    postPcProgress(base, tokenQuery, id, progress, localTs);
                    result.progressToPc++;
                }
            } catch (Exception exc) {
                result.errors++;
                callback.onStatus("《" + title + "》同步失败：" + describe(exc));
            }
        }
        callback.onDone(result);
    }

    private static boolean contentChanged(JSONObject pc, JSONObject local) {
        int pcChapters = pc.optInt("chapterCount", 0);
        int localChapters = local.optInt("chapterCount", 0);
        if (pcChapters > 0 && localChapters > 0 && pcChapters != localChapters) {
            return true;
        }
        long pcChars = pc.optLong("chars", 0);
        long localChars = local.optLong("chars", 0);
        return pcChars > 0 && localChars > 0 && pcChars != localChars;
    }

    private static void postLocalProgress(String bookId, JSONObject progress, long stamp)
            throws Exception {
        JSONObject body = progressBody(progress, stamp);
        postJson(LOCAL_BASE + "/api/book/" + bookId + "/progress", body);
    }

    private static void postPcProgress(
            String base, String tokenQuery, String bookId, JSONObject progress, long stamp
    ) throws Exception {
        JSONObject body = progressBody(progress, stamp);
        body.put("bookId", bookId);
        postJson(base + "/api/sync/progress" + tokenQuery, body);
    }

    private static JSONObject progressBody(JSONObject progress, long stamp) throws Exception {
        JSONObject body = new JSONObject();
        body.put("chapter", progress.optInt("chapter", 0));
        body.put("ratio", progress.optDouble("ratio", 0.0));
        if (progress.has("block")) {
            body.put("block", progress.optInt("block", 0));
        }
        String anchor = progress.optString("anchor", "");
        if (!anchor.isEmpty()) {
            body.put("anchor", anchor);
        }
        body.put("updatedAt", stamp);
        return body;
    }

    private static Map<String, JSONObject> readLocalLibrary(Context context)
            throws Exception {
        Map<String, JSONObject> books = new LinkedHashMap<>();
        File file = new File(new File(context.getFilesDir(), "data"), "library.json");
        if (!file.isFile()) {
            return books;
        }
        String text = new String(readFile(file), StandardCharsets.UTF_8);
        JSONArray array = new JSONArray(text);
        for (int i = 0; i < array.length(); i++) {
            JSONObject item = array.optJSONObject(i);
            if (item != null && !item.optString("id", "").isEmpty()) {
                books.put(item.optString("id"), item);
            }
        }
        return books;
    }

    private static long timestamp(JSONObject book) {
        long stamp = book.optLong("progressUpdatedAt", 0);
        if (stamp > 0) {
            return stamp;
        }
        JSONObject progress = book.optJSONObject("progress");
        if (progress != null) {
            stamp = progress.optLong("updatedAt", 0);
            if (stamp > 0) {
                return stamp;
            }
        }
        return parseIsoSeconds(book.optString("lastReadAt", ""));
    }

    private static long parseIsoSeconds(String raw) {
        String text = raw == null ? "" : raw.trim();
        if (text.isEmpty()) {
            return 0;
        }
        if (text.endsWith("Z")) {
            text = text.substring(0, text.length() - 1) + "+0000";
        }
        if (text.matches(".*[+-]\\d{2}:\\d{2}$")) {
            text = text.substring(0, text.length() - 3) + text.substring(text.length() - 2);
        }
        for (String pattern : new String[]{
                "yyyy-MM-dd'T'HH:mm:ssZ",
                "yyyy-MM-dd'T'HH:mm:ss.SSSZ"
        }) {
            try {
                SimpleDateFormat format = new SimpleDateFormat(pattern, Locale.US);
                Date date = format.parse(text);
                if (date != null) {
                    return date.getTime() / 1000L;
                }
            } catch (Exception ignored) {
                // try the next pattern
            }
        }
        return 0;
    }

    public static String normalize(String raw) throws Exception {
        String text = raw == null ? "" : raw.trim();
        if (text.isEmpty()) {
            throw new IOException("请先填写电脑阅读地址");
        }
        if (!text.matches("^[a-zA-Z][a-zA-Z0-9+.-]*://.*")) {
            text = "http://" + text;
        }
        URL url = new URL(text);
        String protocol = url.getProtocol();
        if (!"http".equalsIgnoreCase(protocol) && !"https".equalsIgnoreCase(protocol)) {
            throw new IOException("只支持 http 或 https 地址");
        }
        if (url.getAuthority() == null || url.getAuthority().isEmpty()) {
            throw new IOException("地址不完整");
        }
        return text;
    }

    private static String getText(String url) throws Exception {
        HttpURLConnection conn = open(url, "GET");
        try {
            int code = conn.getResponseCode();
            byte[] data = readResponse(conn, code);
            if (code < 200 || code >= 300) {
                throw new IOException(errorMessage(code, data));
            }
            return new String(data, StandardCharsets.UTF_8);
        } finally {
            conn.disconnect();
        }
    }

    private static String postJson(String url, JSONObject body) throws Exception {
        HttpURLConnection conn = open(url, "POST");
        try {
            byte[] data = body.toString().getBytes(StandardCharsets.UTF_8);
            conn.setDoOutput(true);
            conn.setRequestProperty("Content-Type", "application/json; charset=utf-8");
            conn.setFixedLengthStreamingMode(data.length);
            try (OutputStream out = conn.getOutputStream()) {
                out.write(data);
            }
            int code = conn.getResponseCode();
            byte[] response = readResponse(conn, code);
            if (code < 200 || code >= 300) {
                throw new IOException(errorMessage(code, response));
            }
            return new String(response, StandardCharsets.UTF_8);
        } finally {
            conn.disconnect();
        }
    }

    private static void postFile(String url, File file) throws Exception {
        HttpURLConnection conn = open(url, "POST");
        try {
            conn.setDoOutput(true);
            conn.setRequestProperty("Content-Type", "application/zip");
            conn.setFixedLengthStreamingMode(file.length());
            try (OutputStream out = conn.getOutputStream();
                 InputStream in = new java.io.FileInputStream(file)) {
                byte[] buffer = new byte[64 * 1024];
                int read;
                while ((read = in.read(buffer)) > 0) {
                    out.write(buffer, 0, read);
                }
            }
            int code = conn.getResponseCode();
            byte[] response = readResponse(conn, code);
            if (code < 200 || code >= 300) {
                throw new IOException(errorMessage(code, response));
            }
        } finally {
            conn.disconnect();
        }
    }

    private static void download(String url, File target) throws Exception {
        HttpURLConnection conn = open(url, "GET");
        try {
            conn.setRequestProperty("Accept", "application/zip");
            int code = conn.getResponseCode();
            if (code < 200 || code >= 300) {
                throw new IOException(errorMessage(code, readResponse(conn, code)));
            }
            long total = 0;
            try (InputStream in = conn.getInputStream();
                 FileOutputStream out = new FileOutputStream(target)) {
                byte[] buffer = new byte[64 * 1024];
                int read;
                while ((read = in.read(buffer)) > 0) {
                    total += read;
                    if (total > MAX_DOWNLOAD_BYTES) {
                        throw new IOException("这本书太大，无法同步");
                    }
                    out.write(buffer, 0, read);
                }
            }
        } finally {
            conn.disconnect();
        }
    }

    private static HttpURLConnection open(String url, String method) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
        conn.setRequestMethod(method);
        conn.setConnectTimeout(15000);
        conn.setReadTimeout(120000);
        conn.setInstanceFollowRedirects(true);
        conn.setRequestProperty("Accept", "application/json, application/zip");
        return conn;
    }

    private static byte[] readResponse(HttpURLConnection conn, int code) throws IOException {
        InputStream stream = code >= 200 && code < 300
                ? conn.getInputStream()
                : conn.getErrorStream();
        if (stream == null) {
            return new byte[0];
        }
        try (InputStream in = stream;
             ByteArrayOutputStream out = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[16 * 1024];
            int read;
            while ((read = in.read(buffer)) > 0) {
                out.write(buffer, 0, read);
                if (out.size() > 4 * 1024 * 1024) {
                    break;
                }
            }
            return out.toByteArray();
        }
    }

    private static String errorMessage(int code, byte[] data) {
        String body = new String(data, StandardCharsets.UTF_8);
        try {
            JSONObject object = new JSONObject(body);
            String error = object.optString("error", "");
            if (!error.isEmpty()) {
                return error;
            }
        } catch (Exception ignored) {
            // fall through to the HTTP status
        }
        if (code == 403) {
            return "电脑链接没有授权，请重新复制电脑上显示的手机阅读链接";
        }
        if (code == 404) {
            return "电脑上的接口不存在，请确认电脑版已更新到最新版本";
        }
        return "电脑返回 HTTP " + code;
    }

    private static byte[] readFile(File file) throws IOException {
        try (InputStream in = new java.io.FileInputStream(file);
             ByteArrayOutputStream out = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[16 * 1024];
            int read;
            while ((read = in.read(buffer)) > 0) {
                out.write(buffer, 0, read);
            }
            return out.toByteArray();
        }
    }

    private static String describe(Throwable exc) {
        String message = exc.getMessage();
        if (message == null || message.isEmpty()) {
            return exc.getClass().getSimpleName();
        }
        if (message.contains("Failed to connect")
                || message.contains("Connection refused")
                || message.contains("ECONNREFUSED")) {
            return "连接不上，请确认电脑阅读器开着、手机和电脑在同一个 Wi-Fi";
        }
        return message;
    }
}
