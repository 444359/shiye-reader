using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Windows.Forms;

internal static class Program
{
    [STAThread]
    private static void Main(string[] args)
    {
        string baseDir = AppDomain.CurrentDomain.BaseDirectory;
        string dataDir = Path.Combine(baseDir, "data");
        string logPath = Path.Combine(dataDir, "launcher.log");
        Action<string> Log = delegate(string message)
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
        };
        Log("launcher start, args=" + string.Join(" ", args));
        string python = Path.Combine(baseDir, "python", "pythonw.exe");
        if (!File.Exists(python))
        {
            python = Path.Combine(baseDir, "python", "python.exe");
        }
        if (!File.Exists(python))
        {
            Log("bundled python missing");
            MessageBox.Show(
                "便携包里缺少 Python 运行库。请重新下载完整的压缩包，不要只复制单个 exe。",
                "拾页",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            return;
        }
        Log("python=" + python);

        string server = Path.Combine(baseDir, "app", "server.py");
        if (!File.Exists(server))
        {
            Log("server.py missing");
            MessageBox.Show(
                "便携包里缺少 app\\server.py。请重新下载完整的压缩包。",
                "拾页",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            return;
        }

#if LAN
        string arguments = "\"" + server + "\" --open --lan";
        string failMessage =
            "手机阅读启动失败。\n\n如果本机阅读器已经在运行，请先在书架点「退出阅读器」，再重新双击本文件。";
#else
        string arguments = "\"" + server + "\" --open";
        string failMessage =
            "阅读器启动失败。\n\n请查看 data\\reader.log，或使用带命令行窗口的版本排查。";
#endif

        StringBuilder extra = new StringBuilder();
        foreach (string arg in args)
        {
            extra.Append(' ');
            if (arg.IndexOf(' ') >= 0)
            {
                extra.Append('"').Append(arg.Replace("\"", "\\\"")).Append('"');
            }
            else
            {
                extra.Append(arg);
            }
        }
        arguments += extra.ToString();

        ProcessStartInfo info = new ProcessStartInfo();
        info.FileName = python;
        info.Arguments = arguments;
        info.WorkingDirectory = baseDir;
        info.UseShellExecute = false;
        info.CreateNoWindow = true;
        info.EnvironmentVariables["SHIYE_DATA_DIR"] = dataDir;
        info.EnvironmentVariables["PYTHONUTF8"] = "1";
        Log("starting: " + arguments);

        try
        {
            Process process = Process.Start(info);
            Log("started pid=" + (process == null ? "null" : process.Id.ToString()));
            if (process != null && process.WaitForExit(1800))
            {
                Log("exited early, code=" + process.ExitCode);
                if (process.ExitCode != 0)
                {
                    MessageBox.Show(failMessage, "拾页", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                }
            }
        }
        catch (Exception ex)
        {
            Log("exception: " + ex);
            MessageBox.Show("启动失败：" + ex.Message, "拾页", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}
