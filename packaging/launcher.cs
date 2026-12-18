using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

[assembly: AssemblyTitle("拾页")]
[assembly: AssemblyDescription("拾页 · 本地图文阅读器")]
[assembly: AssemblyProduct("拾页阅读器")]
[assembly: AssemblyCompany("Shiye")]
[assembly: AssemblyFileVersion("2.5.17.0")]
[assembly: AssemblyVersion("2.5.17.0")]

internal static class Program
{
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool SetDllDirectory(string lpPathName);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr FindWindow(string lpClassName, string lpWindowName);

    [DllImport("user32.dll")]
    private static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

    [DllImport("user32.dll")]
    private static extern bool SetForegroundWindow(IntPtr hWnd);

    [DllImport("user32.dll")]
    private static extern bool IsIconic(IntPtr hWnd);

    [DllImport("user32.dll")]
    private static extern bool IsWindowVisible(IntPtr hWnd);

    [DllImport("user32.dll")]
    private static extern bool SetProcessDpiAwarenessContext(IntPtr value);

    [DllImport("user32.dll")]
    private static extern uint GetDpiForSystem();

    private static string baseDir;
    private static string dataDir;
    private static string logPath;

    private static void Log(string message)
    {
        try
        {
            Directory.CreateDirectory(dataDir);
            File.AppendAllText(
                logPath,
                DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + " " + message + "\r\n",
                Encoding.UTF8
            );
        }
        catch
        {
        }
    }

    private static string RunCapture(string fileName, string arguments, int timeoutMs)
    {
        try
        {
            ProcessStartInfo info = new ProcessStartInfo();
            info.FileName = fileName;
            info.Arguments = arguments;
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            info.RedirectStandardOutput = true;
            info.RedirectStandardError = true;
            using (Process process = Process.Start(info))
            {
                if (process == null) return "";
                if (!process.WaitForExit(timeoutMs))
                {
                    try { process.Kill(); } catch { }
                    return "";
                }
                string output = process.StandardOutput.ReadToEnd();
                string err = process.StandardError.ReadToEnd();
                return (output + "\n" + err).Trim();
            }
        }
        catch
        {
            return "";
        }
    }

    private static string FirstExistingFile(string[] paths)
    {
        foreach (string path in paths)
        {
            if (!string.IsNullOrEmpty(path) && File.Exists(path)) return path;
        }
        return "";
    }

    private static string TailscaleIp()
    {
        string[] cliPaths = new string[]
        {
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), @"Tailscale\tailscale.exe"),
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86), @"Tailscale\tailscale.exe")
        };
        string cli = FirstExistingFile(cliPaths);
        if (cli == "") return "";
        string output = RunCapture(cli, "ip -4", 3000);
        if (output == "") return "";
        foreach (string raw in output.Split(new char[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries))
        {
            string line = raw.Trim();
            if (line.StartsWith("100.") || line.Contains(".")) return line;
        }
        return "";
    }

    private static void EnsureTailscaleOpen()
    {
        try
        {
            string pf = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
            string cli = Path.Combine(pf, @"Tailscale\tailscale.exe");
            string ipn = Path.Combine(pf, @"Tailscale\tailscale-ipn.exe");
            bool present = Process.GetProcessesByName("tailscale-ipn").Length > 0;
            if (!present && File.Exists(ipn))
            {
                Log("tailscale-ipn not running, starting");
                try
                {
                    ProcessStartInfo info = new ProcessStartInfo();
                    info.FileName = ipn;
                    info.UseShellExecute = false;
                    Process.Start(info);
                }
                catch (Exception ex)
                {
                    Log("tailscale-ipn start failed: " + ex.Message);
                }
            }
            if (!File.Exists(cli))
            {
                Log("tailscale cli not found at " + cli);
                return;
            }
            string ip = TailscaleIp();
            if (ip == "")
            {
                Log("tailscale not connected; trying service start and tailscale up");
                RunCapture("sc.exe", "start Tailscale", 4000);
                RunCapture(cli, "up", 8000);
                for (int i = 0; i < 12 && ip == ""; i++)
                {
                    Thread.Sleep(500);
                    ip = TailscaleIp();
                }
            }
            Log("tailscale ip=" + (ip == "" ? "unavailable" : ip));
        }
        catch (Exception ex)
        {
            Log("ensure tailscale error: " + ex.Message);
        }
    }

    private static void EnsureHandoffStation()
    {
        try
        {
            string dir = Environment.GetEnvironmentVariable("SHIYE_HANDOFF_DIR");
            if (string.IsNullOrEmpty(dir)) dir = @"C:\Users\Jacob\shiye-handoff";
            string serverPy = Path.Combine(dir, "server.py");
            if (!File.Exists(serverPy))
            {
                Log("handoff server.py not found at " + dir);
                return;
            }
            string host = TailscaleIp();
            if (host == "")
            {
                string envHost = Environment.GetEnvironmentVariable("HANDOFF_HOST");
                host = string.IsNullOrEmpty(envHost) ? "100.104.139.48" : envHost;
            }
            if (IsPortOpen(host, 8780, 200))
            {
                Log("handoff already listening on " + host + ":8780");
                return;
            }
            string python = Path.Combine(baseDir, @"python\python.exe");
            if (!File.Exists(python)) python = Path.Combine(baseDir, @"python\pythonw.exe");
            if (!File.Exists(python))
            {
                Log("handoff not started: bundled python missing");
                return;
            }
            string log = Path.Combine(dir, "auto.log");
            string args = "/d /s /c \"\"" + python + "\" \"" + serverPy + "\" >> \"" + log + "\" 2>&1\"";
            ProcessStartInfo info = new ProcessStartInfo();
            info.FileName = Environment.GetEnvironmentVariable("ComSpec");
            if (string.IsNullOrEmpty(info.FileName)) info.FileName = "cmd.exe";
            info.Arguments = args;
            info.WorkingDirectory = dir;
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            info.EnvironmentVariables["HANDOFF_HOST"] = host;
            info.EnvironmentVariables["HANDOFF_PORT"] = "8780";
            info.EnvironmentVariables["PYTHONUTF8"] = "1";
            Process.Start(info);
            Log("starting handoff station on " + host + ":8780");
            for (int i = 0; i < 20; i++)
            {
                Thread.Sleep(250);
                if (IsPortOpen(host, 8780, 150))
                {
                    Log("handoff ready on " + host + ":8780");
                    return;
                }
            }
            Log("handoff start requested but port " + host + ":8780 not open yet");
        }
        catch (Exception ex)
        {
            Log("ensure handoff error: " + ex.Message);
        }
    }

    private static void EnsureBackgroundServices()
    {
        EnsureTailscaleOpen();
        EnsureHandoffStation();
    }

    [STAThread]
    private static void Main(string[] args)
    {
        // Be per-monitor DPI aware before creating any WinForms/WebView2
        // handles; otherwise Windows bitmap-scales the window at 150%/200%
        // and WebView2 content looks blurry on 4K displays.
        try
        {
            SetProcessDpiAwarenessContext(new IntPtr(-4)); // PER_MONITOR_AWARE_V2
        }
        catch
        {
        }
        baseDir = AppDomain.CurrentDomain.BaseDirectory;
        dataDir = Path.Combine(baseDir, "data");
        logPath = Path.Combine(dataDir, "launcher.log");

        bool noBrowser = false;
        bool lan = false;
        foreach (string arg in args)
        {
            if (arg == "--no-browser") noBrowser = true;
            if (arg == "--lan") lan = true;
        }
        Log("launcher start, args=" + string.Join(" ", args));
        // Opening Shiye also brings up Tailscale and the handoff station so
        // the Mac side can reach this computer without manual steps.
        Thread backgroundServices = new Thread(EnsureBackgroundServices);
        backgroundServices.IsBackground = true;
        backgroundServices.Start();

        string webviewDir = Path.Combine(baseDir, "webview2");
        AppDomain.CurrentDomain.AssemblyResolve += delegate(object sender, ResolveEventArgs e)
        {
            try
            {
                string shortName = new AssemblyName(e.Name).Name;
                string candidate = Path.Combine(webviewDir, shortName + ".dll");
                if (File.Exists(candidate))
                {
                    return Assembly.LoadFrom(candidate);
                }
            }
            catch
            {
            }
            return null;
        };

        string url = "";
        bool startedByUs = false;
        string error = "";
        if (!EnsureServer(lan, out url, out startedByUs, out error))
        {
            Log("start failed: " + error);
            MessageBox.Show(error, "拾页", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return;
        }
        Log("server ready at " + url + ", startedByUs=" + startedByUs);
        if (noBrowser)
        {
            return;
        }

        IntPtr existingWindow = FindWindow(null, "拾页");
        if (existingWindow != IntPtr.Zero)
        {
            if (!IsWindowVisible(existingWindow))
            {
                ShowWindow(existingWindow, 5);
            }
            else if (IsIconic(existingWindow))
            {
                ShowWindow(existingWindow, 9);
            }
            SetForegroundWindow(existingWindow);
            return;
        }

        try
        {
            SetDllDirectory(webviewDir);
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            RunApp(url, startedByUs);
        }
        catch (Exception ex)
        {
            Log("app window failed: " + ex);
            OpenInBrowser(url);
        }
    }

    private static bool IsReader(string url)
    {
        try
        {
            HttpWebRequest request = (HttpWebRequest)WebRequest.Create(url + "api/health");
            request.Proxy = null;
            request.Method = "GET";
            request.Timeout = 600;
            request.ReadWriteTimeout = 600;
            using (WebResponse response = request.GetResponse())
            using (StreamReader reader = new StreamReader(response.GetResponseStream(), Encoding.UTF8))
            {
                string text = reader.ReadToEnd();
                return text.IndexOf("shiye", StringComparison.OrdinalIgnoreCase) >= 0;
            }
        }
        catch
        {
            return false;
        }
    }

    private static bool IsPortOpen(string host, int port, int timeoutMs)
    {
        TcpClient client = null;
        try
        {
            client = new TcpClient();
            IAsyncResult ar = client.BeginConnect(host, port, null, null);
            if (!ar.AsyncWaitHandle.WaitOne(timeoutMs, false))
            {
                client.Close();
                return false;
            }
            client.EndConnect(ar);
            client.Close();
            return true;
        }
        catch
        {
            try
            {
                if (client != null) client.Close();
            }
            catch
            {
            }
            return false;
        }
    }

    private static string FindExistingReader()
    {
        for (int port = 8765; port <= 8775; port++)
        {
            if (!IsPortOpen("127.0.0.1", port, 80)) continue;
            string url = "http://127.0.0.1:" + port + "/";
            if (IsReader(url)) return url;
        }
        return "";
    }

    private static bool EnsureServer(bool lan, out string url, out bool startedByUs, out string error)
    {
        url = "";
        startedByUs = false;
        error = "";
        string existing = FindExistingReader();
        if (existing != "")
        {
            url = existing;
            return true;
        }

        string python = Path.Combine(baseDir, @"python\pythonw.exe");
        if (!File.Exists(python)) python = Path.Combine(baseDir, @"python\python.exe");
        if (!File.Exists(python))
        {
            error = "便携包里缺少 Python 运行库。请重新下载完整的压缩包，不要只复制单个 exe。";
            return false;
        }
        string server = Path.Combine(baseDir, @"app\server.py");
        if (!File.Exists(server))
        {
            error = "便携包里缺少 app\\server.py。请重新下载完整的压缩包。";
            return false;
        }

        string arguments = "\"" + server + "\" --no-browser";
        if (lan) arguments += " --lan";

        ProcessStartInfo info = new ProcessStartInfo();
        info.FileName = python;
        info.Arguments = arguments;
        info.WorkingDirectory = baseDir;
        info.UseShellExecute = false;
        info.CreateNoWindow = true;
        info.EnvironmentVariables["SHIYE_DATA_DIR"] = dataDir;
        info.EnvironmentVariables["PYTHONUTF8"] = "1";
        Log("starting: " + arguments);

        Process process = null;
        try
        {
            process = Process.Start(info);
            Log("started pid=" + (process == null ? "null" : process.Id.ToString()));
        }
        catch (Exception ex)
        {
            error = "启动失败：" + ex.Message;
            return false;
        }

        Stopwatch watch = Stopwatch.StartNew();
        while (watch.ElapsedMilliseconds < 25000)
        {
            string found = FindExistingReader();
            if (found != "")
            {
                url = found;
                startedByUs = true;
                return true;
            }
            if (process != null && process.HasExited)
            {
                Log("server exited early, code=" + process.ExitCode);
                found = FindExistingReader();
                if (found != "")
                {
                    url = found;
                    startedByUs = true;
                    return true;
                }
                if (process.ExitCode == 0)
                {
                    error = "阅读器未能启动（端口可能被占用）。请查看 data\\reader.log。";
                }
                else
                {
                    error = "阅读器启动失败。请查看 data\\reader.log，或使用启动阅读器.cmd 排查。";
                }
                return false;
            }
            Thread.Sleep(200);
        }
        error = "阅读器启动超时。请查看 data\\reader.log。";
        Log("server start timeout");
        try
        {
            if (process != null && !process.HasExited) process.Kill();
        }
        catch
        {
        }
        return false;
    }

    private static void ShutdownServer(string url)
    {
        try
        {
            HttpWebRequest request = (HttpWebRequest)WebRequest.Create(url + "api/shutdown");
            request.Proxy = null;
            request.Method = "POST";
            request.ContentType = "application/json";
            request.Timeout = 1200;
            request.ReadWriteTimeout = 1200;
            byte[] body = Encoding.UTF8.GetBytes("{}");
            request.ContentLength = body.Length;
            using (Stream stream = request.GetRequestStream())
            {
                stream.Write(body, 0, body.Length);
            }
            using (WebResponse response = request.GetResponse())
            {
            }
        }
        catch
        {
        }
    }

    private static void RunApp(string url, bool startedByUs)
    {
        float scale = 1f;
        try
        {
            uint dpi = GetDpiForSystem();
            if (dpi >= 96) scale = dpi / 96f;
        }
        catch
        {
            scale = 1f;
        }
        Form form = new Form();
        form.Text = "拾页";
        form.AutoScaleMode = AutoScaleMode.None;
        form.ClientSize = new Size((int)(1120 * scale), (int)(800 * scale));
        form.MinimumSize = new Size((int)(900 * scale), (int)(600 * scale));
        form.StartPosition = FormStartPosition.CenterScreen;
        form.BackColor = Color.FromArgb(246, 240, 228);
        try
        {
            form.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        }
        catch
        {
            try
            {
                string ico = Path.Combine(baseDir, "shiye.ico");
                if (File.Exists(ico)) form.Icon = new Icon(ico);
            }
            catch
            {
            }
        }

        WebView2 view = new WebView2();
        view.Dock = DockStyle.Fill;
        form.Controls.Add(view);

        string userDataDir = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "Shiye",
            "WebView2"
        );
        bool fallback = false;
        bool serverGone = false;
        bool ready = false;
        bool allowExit = false;
        bool trayTipShown = false;
        int failures = 0;

        NotifyIcon tray = new NotifyIcon();
        tray.Icon = form.Icon != null ? form.Icon : SystemIcons.Application;
        tray.Text = "拾页 · 后台同步中";
        ContextMenuStrip trayMenu = new ContextMenuStrip();
        ToolStripMenuItem openMenuItem = new ToolStripMenuItem("打开拾页");
        ToolStripMenuItem exitMenuItem = new ToolStripMenuItem("退出拾页");
        trayMenu.Items.Add(openMenuItem);
        trayMenu.Items.Add(exitMenuItem);
        tray.ContextMenuStrip = trayMenu;

        Action showWindow = delegate
        {
            if (!form.Visible) form.Show();
            if (form.WindowState == FormWindowState.Minimized)
            {
                form.WindowState = FormWindowState.Normal;
            }
            form.Activate();
            form.BringToFront();
        };
        openMenuItem.Click += delegate { showWindow(); };
        tray.DoubleClick += delegate { showWindow(); };
        exitMenuItem.Click += delegate
        {
            allowExit = true;
            tray.Visible = false;
            form.Close();
        };
        tray.Visible = true;

        System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer();
        timer.Interval = 2000;
        timer.Tick += delegate
        {
            if (!ready) return;
            if (IsReader(url))
            {
                failures = 0;
                return;
            }
            failures++;
            if (failures >= 2)
            {
                Log("health monitor: server stopped, closing window");
                serverGone = true;
                allowExit = true;
                timer.Stop();
                form.Close();
            }
        };

        form.Shown += async (sender, shownArgs) =>
        {
            try
            {
                Directory.CreateDirectory(userDataDir);
                CoreWebView2Environment env = await CoreWebView2Environment.CreateAsync(null, userDataDir, null);
                await view.EnsureCoreWebView2Async(env);
                view.CoreWebView2.Settings.IsStatusBarEnabled = false;
                view.CoreWebView2.Settings.AreDevToolsEnabled = false;
                view.CoreWebView2.Navigate(url);
                ready = true;
                timer.Start();
            }
            catch (Exception ex)
            {
                Log("WebView2 init failed: " + ex);
                fallback = true;
                allowExit = true;
                ready = false;
                timer.Stop();
                try
                {
                    form.Close();
                }
                catch
                {
                }
            }
        };

        form.FormClosing += delegate(object sender, FormClosingEventArgs e)
        {
            Log("form closing reason=" + e.CloseReason + " allowExit=" + allowExit + " fallback=" + fallback + " serverGone=" + serverGone);
            // Closing the window hides the app to the system tray so background
            // auto-sync keeps running; use tray menu or page "退出阅读器" to quit.
            if (!allowExit && !fallback && !serverGone && e.CloseReason != CloseReason.WindowsShutDown)
            {
                e.Cancel = true;
                form.Hide();
                if (!trayTipShown)
                {
                    trayTipShown = true;
                    try
                    {
                        tray.ShowBalloonTip(
                            3000,
                            "拾页仍在后台运行",
                            "窗口已收起到托盘，自动同步继续。双击托盘图标重新打开；右键托盘图标可退出。",
                            ToolTipIcon.Info
                        );
                    }
                    catch
                    {
                    }
                }
                Log("window hidden to tray");
                return;
            }
            timer.Stop();
            tray.Visible = false;
            if (startedByUs && !fallback && !serverGone)
            {
                Log("app exiting, shutting down server");
                ShutdownServer(url);
            }
        };

        try
        {
            Application.Run(form);
        }
        finally
        {
            try
            {
                tray.Visible = false;
                tray.Dispose();
                trayMenu.Dispose();
            }
            catch
            {
            }
        }
        if (fallback)
        {
            Log("fallback to browser app mode");
            OpenInBrowser(url);
        }
    }

    private static string FirstExisting(string[] paths)
    {
        foreach (string path in paths)
        {
            if (File.Exists(path)) return path;
        }
        return "";
    }

    private static void OpenInBrowser(string url)
    {
        try
        {
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            string pf = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
            string pf86 = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86);
            string edge = FirstExisting(new string[]
            {
                Path.Combine(pf86, @"Microsoft\Edge\Application\msedge.exe"),
                Path.Combine(pf, @"Microsoft\Edge\Application\msedge.exe"),
                Path.Combine(local, @"Microsoft\Edge\Application\msedge.exe")
            });
            if (edge != "")
            {
                string profile = Path.Combine(local, @"Shiye\app-window");
                Process.Start(edge, "--user-data-dir=\"" + profile + "\" --no-first-run --no-default-browser-check --new-window --app=" + url + " --start-maximized");
                return;
            }
            string chrome = FirstExisting(new string[]
            {
                Path.Combine(pf, @"Google\Chrome\Application\chrome.exe"),
                Path.Combine(pf86, @"Google\Chrome\Application\chrome.exe"),
                Path.Combine(local, @"Google\Chrome\Application\chrome.exe")
            });
            if (chrome != "")
            {
                string profile = Path.Combine(local, @"Shiye\chrome-app");
                Process.Start(chrome, "--user-data-dir=\"" + profile + "\" --no-first-run --no-default-browser-check --new-window --app=" + url + " --start-maximized");
                return;
            }
            Process.Start(url);
        }
        catch (Exception ex)
        {
            Log("open browser failed: " + ex);
            MessageBox.Show("无法打开阅读界面：" + ex.Message, "拾页", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}
