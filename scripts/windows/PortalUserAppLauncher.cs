using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;

namespace NercarPortal
{
    internal sealed class LauncherStatusWindow
    {
        private readonly bool _headless;
        private Thread _uiThread;
        private Form _form;
        private Label _titleLabel;
        private Label _statusLabel;
        private ProgressBar _progressBar;
        private readonly ManualResetEventSlim _ready = new ManualResetEventSlim(false);
        private volatile bool _closed;

        public LauncherStatusWindow(bool headless)
        {
            _headless = headless;
        }

        public void Show(string title, string initialStatus, bool marquee)
        {
            if (_headless || _closed)
            {
                return;
            }
            if (_form != null)
            {
                Update(initialStatus, marquee ? -1 : 0);
                return;
            }

            _uiThread = new Thread(delegate()
            {
                try
                {
                    Application.EnableVisualStyles();
                    Form form = new Form();
                    form.Text = "Nercar 仿真门户";
                    form.StartPosition = FormStartPosition.CenterScreen;
                    form.FormBorderStyle = FormBorderStyle.FixedDialog;
                    form.MaximizeBox = false;
                    form.MinimizeBox = false;
                    form.ControlBox = false;
                    form.TopMost = true;
                    form.Width = 460;
                    form.Height = 165;
                    form.BackColor = Color.White;

                    Label titleLabel = new Label();
                    titleLabel.Text = title;
                    titleLabel.Font = new Font("Microsoft YaHei UI", 10.5f, FontStyle.Bold);
                    titleLabel.ForeColor = Color.FromArgb(15, 23, 42);
                    titleLabel.AutoSize = false;
                    titleLabel.SetBounds(22, 18, 408, 26);

                    Label statusLabel = new Label();
                    statusLabel.Text = initialStatus;
                    statusLabel.Font = new Font("Microsoft YaHei UI", 9.0f, FontStyle.Regular);
                    statusLabel.ForeColor = Color.FromArgb(71, 85, 105);
                    statusLabel.AutoSize = false;
                    statusLabel.SetBounds(22, 48, 408, 34);

                    ProgressBar bar = new ProgressBar();
                    bar.SetBounds(22, 90, 408, 22);
                    bar.Minimum = 0;
                    bar.Maximum = 100;
                    if (marquee)
                    {
                        bar.Style = ProgressBarStyle.Marquee;
                        bar.MarqueeAnimationSpeed = 28;
                    }
                    else
                    {
                        bar.Style = ProgressBarStyle.Continuous;
                        bar.Value = 0;
                    }

                    form.Controls.Add(titleLabel);
                    form.Controls.Add(statusLabel);
                    form.Controls.Add(bar);

                    _form = form;
                    _titleLabel = titleLabel;
                    _statusLabel = statusLabel;
                    _progressBar = bar;

                    form.Shown += delegate { _ready.Set(); };
                    Application.Run(form);
                }
                catch
                {
                    _ready.Set();
                }
            });
            _uiThread.SetApartmentState(ApartmentState.STA);
            _uiThread.IsBackground = true;
            _uiThread.Start();
            _ready.Wait(3000);
        }

        public void Update(string statusText, int percent)
        {
            if (_headless || _closed || _form == null || _form.IsDisposed)
            {
                return;
            }
            try
            {
                if (_form.InvokeRequired)
                {
                    _form.BeginInvoke((MethodInvoker)delegate
                    {
                        ApplyUpdate(statusText, percent);
                    });
                }
                else
                {
                    ApplyUpdate(statusText, percent);
                }
            }
            catch
            {
                // Ignore UI race during shutdown.
            }
        }

        private void ApplyUpdate(string statusText, int percent)
        {
            if (_form == null || _form.IsDisposed)
            {
                return;
            }
            if (_statusLabel != null)
            {
                _statusLabel.Text = statusText;
            }
            if (_progressBar != null)
            {
                if (percent < 0)
                {
                    if (_progressBar.Style != ProgressBarStyle.Marquee)
                    {
                        _progressBar.Style = ProgressBarStyle.Marquee;
                        _progressBar.MarqueeAnimationSpeed = 28;
                    }
                }
                else
                {
                    if (_progressBar.Style != ProgressBarStyle.Continuous)
                    {
                        _progressBar.Style = ProgressBarStyle.Continuous;
                    }
                    int clamped = Math.Max(0, Math.Min(100, percent));
                    _progressBar.Value = clamped;
                }
            }
        }

        public void Close()
        {
            if (_closed)
            {
                return;
            }
            _closed = true;
            Form form = _form;
            if (form != null && !form.IsDisposed)
            {
                try
                {
                    if (form.InvokeRequired)
                    {
                        form.BeginInvoke((MethodInvoker)delegate
                        {
                            try { form.Close(); } catch { }
                        });
                    }
                    else
                    {
                        form.Close();
                    }
                }
                catch
                {
                    // Ignore close errors.
                }
            }
            if (_uiThread != null && _uiThread.IsAlive)
            {
                _uiThread.Join(1500);
            }
        }
    }

    internal static class PortalUserAppLauncher
    {
        private const string DefaultAppsRoot = @"C:\PortalUserApps";
        private const string DefaultStateRoot = @"C:\ProgramData\NercarPortal";
        private const uint JobObjectLimitKillOnJobClose = 0x2000;
        private const int JobObjectExtendedLimitInformation = 9;
        private const uint CtrlBreakEvent = 1;
        private const uint ProcessQueryLimitedInformation = 0x1000;

        private static readonly Regex AppCodeRegex = new Regex(@"^[a-z0-9][a-z0-9-]{1,47}$", RegexOptions.Compiled);
        private static readonly Regex SemverRegex = new Regex(@"^\d+\.\d+\.\d+(-[A-Za-z0-9.]+)?$", RegexOptions.Compiled);
        private static readonly Regex Sha256Regex = new Regex(@"^[a-fA-F0-9]{64}$", RegexOptions.Compiled);
        private static readonly Regex ForbiddenArgsRegex = new Regex(@"[\r\n&|<>^%`;]", RegexOptions.Compiled);

        private static string _stateRoot = DefaultStateRoot;
        private static bool _headless;

        private delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

        [StructLayout(LayoutKind.Sequential)]
        private struct IO_COUNTERS
        {
            public ulong ReadOperationCount;
            public ulong WriteOperationCount;
            public ulong OtherOperationCount;
            public ulong ReadTransferCount;
            public ulong WriteTransferCount;
            public ulong OtherTransferCount;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct JOBOBJECT_BASIC_LIMIT_INFORMATION
        {
            public long PerProcessUserTimeLimit;
            public long PerJobUserTimeLimit;
            public uint LimitFlags;
            public UIntPtr MinimumWorkingSetSize;
            public UIntPtr MaximumWorkingSetSize;
            public uint ActiveProcessLimit;
            public UIntPtr Affinity;
            public uint PriorityClass;
            public uint SchedulingClass;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        {
            public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
            public IO_COUNTERS IoInfo;
            public UIntPtr ProcessMemoryLimit;
            public UIntPtr JobMemoryLimit;
            public UIntPtr PeakProcessMemoryUsed;
            public UIntPtr PeakJobMemoryUsed;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr CreateJobObject(IntPtr lpJobAttributes, string lpName);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool SetInformationJobObject(
            IntPtr hJob,
            int infoType,
            IntPtr lpJobObjectInfo,
            uint cbJobObjectInfoLength);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool AssignProcessToJobObject(IntPtr hJob, IntPtr hProcess);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool IsProcessInJob(IntPtr hProcess, IntPtr hJob, out bool result);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern IntPtr OpenProcess(uint dwDesiredAccess, bool bInheritHandle, uint dwProcessId);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool TerminateJobObject(IntPtr hJob, uint uExitCode);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool CloseHandle(IntPtr hObject);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool GenerateConsoleCtrlEvent(uint dwCtrlEvent, uint dwProcessGroupId);

        [DllImport("user32.dll")]
        private static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);

        [DllImport("user32.dll")]
        private static extern bool IsWindowVisible(IntPtr hWnd);

        [DllImport("user32.dll")]
        private static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);

        [STAThread]
        private static int Main(string[] args)
        {
            _headless = string.Equals(Environment.GetEnvironmentVariable("NERCAR_LAUNCHER_HEADLESS"), "1", StringComparison.OrdinalIgnoreCase);
            string envAppsRoot = Environment.GetEnvironmentVariable("NERCAR_USERAPPS_ROOT");
            string envStateRoot = Environment.GetEnvironmentVariable("NERCAR_STATE_ROOT");
            string appsRoot = Path.GetFullPath(string.IsNullOrEmpty(envAppsRoot) ? DefaultAppsRoot : envAppsRoot);
            _stateRoot = Path.GetFullPath(string.IsNullOrEmpty(envStateRoot) ? DefaultStateRoot : envStateRoot);

            try
            {
                ServicePointManager.SecurityProtocol |= (SecurityProtocolType)3072;
            }
            catch
            {
                // Keep default TLS configuration on older .NET runtimes.
            }

            Dictionary<string, string> opts = ParseArguments(args);
            string appCode;
            string version;
            string entryFile;
            if (!opts.TryGetValue("app-code", out appCode) || !AppCodeRegex.IsMatch(appCode))
            {
                return Fail(2, "rejected_app_code", appCode ?? string.Empty, "应用标识参数无效（--app-code）。");
            }
            if (!opts.TryGetValue("version", out version) || !SemverRegex.IsMatch(version))
            {
                return Fail(2, "rejected_version", version ?? string.Empty, "应用版本号参数无效（--version）。");
            }
            if (!opts.TryGetValue("entry", out entryFile) || string.IsNullOrEmpty(entryFile))
            {
                return Fail(2, "rejected_entry", string.Empty, "应用入口文件参数缺失（--entry）。");
            }

            string normalizedEntry = entryFile.Replace('/', '\\').TrimStart('\\');
            if (normalizedEntry.Contains("..") || Path.IsPathRooted(normalizedEntry) || !normalizedEntry.EndsWith(".exe", StringComparison.OrdinalIgnoreCase))
            {
                return Fail(2, "rejected_entry_traversal", normalizedEntry, "应用入口路径包含非法目录穿越或非 .exe 文件。");
            }

            string expectedSha = string.Empty;
            opts.TryGetValue("sha256", out expectedSha);
            if (!string.IsNullOrEmpty(expectedSha) && !Sha256Regex.IsMatch(expectedSha))
            {
                return Fail(2, "rejected_sha256", expectedSha, "安装包 SHA-256 校验参数格式非法。");
            }

            string packageUrl = string.Empty;
            opts.TryGetValue("package-url", out packageUrl);
            string packageFormat = "exe";
            string rawFmt;
            if (opts.TryGetValue("package-format", out rawFmt) && !string.IsNullOrEmpty(rawFmt))
            {
                packageFormat = rawFmt.Trim().ToLowerInvariant();
                if (packageFormat != "exe" && packageFormat != "zip")
                {
                    return Fail(2, "rejected_package_format", packageFormat, "安装包格式仅支持 exe 或 zip。");
                }
            }

            string safeArgs = string.Empty;
            if (opts.TryGetValue("args", out safeArgs) && !string.IsNullOrEmpty(safeArgs))
            {
                if (ForbiddenArgsRegex.IsMatch(safeArgs))
                {
                    return Fail(2, "rejected_args", safeArgs, "启动参数包含禁止的控制或 Shell 元字符。");
                }
            }

            LauncherStatusWindow statusWindow = new LauncherStatusWindow(_headless);
            string targetExe = null;
            string versionRoot = null;
            try
            {
                int resolveCode = ResolveOrPullTargetExe(
                    appsRoot,
                    appCode,
                    version,
                    normalizedEntry,
                    expectedSha,
                    packageUrl,
                    packageFormat,
                    statusWindow,
                    out targetExe,
                    out versionRoot);
                if (resolveCode != 0)
                {
                    statusWindow.Close();
                    return resolveCode;
                }

                string taskId;
                if (!opts.TryGetValue("task-id", out taskId) || string.IsNullOrEmpty(taskId))
                {
                    taskId = "win_" + Guid.NewGuid().ToString("N").Substring(0, 12);
                }

                string sessionTemp = Path.Combine(_stateRoot, "tmp", taskId);
                string localOutput = Path.Combine(_stateRoot, "output", taskId);
                string cancelFlag = Path.Combine(_stateRoot, "cancel", taskId + ".flag");
                string statusFile = Path.Combine(localOutput, "status.json");
                string workspaceDir = Directory.Exists(@"U:\") ? @"U:\" : @"C:\Users\Public\Documents";

                Directory.CreateDirectory(sessionTemp);
                Directory.CreateDirectory(localOutput);
                Directory.CreateDirectory(Path.Combine(_stateRoot, "cancel"));

                string remoteOutputRoot = Path.Combine(workspaceDir, "Output", taskId);
                string expandedArgs = (safeArgs ?? string.Empty)
                    .Replace("{workspace_dir}", workspaceDir)
                    .Replace("{output_dir}", localOutput)
                    .Replace("{task_id}", taskId);

                statusWindow.Show(
                    "正在启动仿真应用：" + appCode + " v" + version,
                    "正在启动 " + Path.GetFileName(targetExe) + "（首次解压运行环境可能需要数秒，请稍候）...",
                    true);

                IntPtr jobHandle = CreateKillOnCloseJob();
                try
                {
                    ProcessStartInfo startInfo = new ProcessStartInfo
                    {
                        FileName = targetExe,
                        Arguments = expandedArgs,
                        WorkingDirectory = Path.GetDirectoryName(targetExe) ?? versionRoot,
                        UseShellExecute = false,
                        CreateNoWindow = _headless
                    };
                    startInfo.EnvironmentVariables["TEMP"] = sessionTemp;
                    startInfo.EnvironmentVariables["TMP"] = sessionTemp;
                    startInfo.EnvironmentVariables["NERCAR_TASK_ID"] = taskId;
                    startInfo.EnvironmentVariables["NERCAR_WORKSPACE_DIR"] = workspaceDir;
                    startInfo.EnvironmentVariables["NERCAR_OUTPUT_DIR"] = localOutput;
                    startInfo.EnvironmentVariables["NERCAR_STATUS_FILE"] = statusFile;
                    string endpoint;
                    if (opts.TryGetValue("sdk-endpoint", out endpoint) && !string.IsNullOrEmpty(endpoint))
                    {
                        startInfo.EnvironmentVariables["NERCAR_SDK_ENDPOINT"] = endpoint;
                    }
                    string token;
                    if (opts.TryGetValue("app-token", out token) && !string.IsNullOrEmpty(token))
                    {
                        startInfo.EnvironmentVariables["NERCAR_APP_TOKEN"] = token;
                    }

                    WriteLog("start", "task=" + taskId + " exe=" + targetExe);
                    DateTime startedAt = DateTime.UtcNow;
                    Process child = Process.Start(startInfo);
                    if (child == null)
                    {
                        statusWindow.Close();
                        return Fail(1, "start_null", targetExe, "操作系统未能创建目标应用进程。");
                    }

                    if (jobHandle != IntPtr.Zero)
                    {
                        AssignProcessToJobObject(jobHandle, child.Handle);
                    }

                    bool splashDismissed = false;
                    bool sawChildWindow = false;
                    bool cancelSent = false;
                    DateTime cancelSentAt = DateTime.MinValue;
                    uint selfPid = (uint)Process.GetCurrentProcess().Id;

                    while (!child.HasExited)
                    {
                        if (!splashDismissed)
                        {
                            if (HasVisibleWindowInJob(jobHandle, child, selfPid))
                            {
                                sawChildWindow = true;
                                splashDismissed = true;
                                statusWindow.Close();
                            }
                            else if ((DateTime.UtcNow - startedAt).TotalSeconds >= 20)
                            {
                                splashDismissed = true;
                                statusWindow.Close();
                            }
                        }

                        if (!cancelSent && File.Exists(cancelFlag))
                        {
                            WriteLog("cancel_requested", "task=" + taskId);
                            try
                            {
                                GenerateConsoleCtrlEvent(CtrlBreakEvent, (uint)child.Id);
                            }
                            catch
                            {
                                // GUI apps without console ignore CTRL_BREAK_EVENT.
                            }
                            cancelSent = true;
                            cancelSentAt = DateTime.UtcNow;
                        }
                        else if (cancelSent && (DateTime.UtcNow - cancelSentAt).TotalSeconds >= 5)
                        {
                            WriteLog("cancel_force_terminate_job", "task=" + taskId);
                            if (jobHandle != IntPtr.Zero)
                            {
                                TerminateJobObject(jobHandle, 137);
                            }
                            else
                            {
                                try { child.Kill(); } catch { }
                            }
                            break;
                        }
                        Thread.Sleep(250);
                    }

                    statusWindow.Close();
                    child.WaitForExit(3000);
                    CopyOutputsToUserSpace(localOutput, remoteOutputRoot);
                    int exitCode = child.HasExited ? child.ExitCode : 137;
                    WriteLog("exit", "task=" + taskId + " code=" + exitCode);

                    if (exitCode != 0 && !sawChildWindow && (DateTime.UtcNow - startedAt).TotalSeconds < 5)
                    {
                        ShowErrorDialog("应用启动后异常退出（退出码 " + exitCode + "）。\r\n目标程序：" + targetExe);
                    }
                    return exitCode;
                }
                catch (Exception ex)
                {
                    statusWindow.Close();
                    return Fail(1, "failed", ex.GetType().Name + ": " + ex.Message, "启动目标程序失败：" + ex.Message);
                }
                finally
                {
                    if (jobHandle != IntPtr.Zero)
                    {
                        CloseHandle(jobHandle);
                    }
                    TryDeleteDirectory(sessionTemp);
                    try { if (File.Exists(cancelFlag)) File.Delete(cancelFlag); } catch { }
                }
            }
            finally
            {
                statusWindow.Close();
            }
        }

        private static int ResolveOrPullTargetExe(
            string appsRoot,
            string appCode,
            string version,
            string normalizedEntry,
            string expectedSha,
            string packageUrl,
            string packageFormat,
            LauncherStatusWindow statusWindow,
            out string targetExe,
            out string versionRoot)
        {
            targetExe = null;
            versionRoot = null;

            string preSyncedVersionRoot = Path.GetFullPath(Path.Combine(appsRoot, appCode, "v" + version));
            string preSyncedExe = Path.GetFullPath(Path.Combine(preSyncedVersionRoot, normalizedEntry));
            if (!preSyncedExe.StartsWith(appsRoot + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
            {
                return Fail(3, "rejected_path_escape", preSyncedExe, "目标执行路径超出允许目录范围。");
            }
            if (File.Exists(preSyncedExe))
            {
                if (!string.IsNullOrEmpty(expectedSha) && packageFormat == "exe")
                {
                    string actualSha = ComputeSha256(preSyncedExe);
                    if (!string.Equals(actualSha, expectedSha, StringComparison.OrdinalIgnoreCase))
                    {
                        return Fail(5, "sha256_mismatch", "expected=" + expectedSha + " actual=" + actualSha, "本地预同步安装包 SHA-256 校验不一致，已阻止执行。");
                    }
                }
                targetExe = preSyncedExe;
                versionRoot = preSyncedVersionRoot;
                return 0;
            }

            string cacheRoot = Path.GetFullPath(Path.Combine(_stateRoot, "cache"));
            string cacheVersionRoot = Path.GetFullPath(Path.Combine(cacheRoot, appCode, "v" + version));
            string cacheExe = Path.GetFullPath(Path.Combine(cacheVersionRoot, normalizedEntry));
            if (!cacheExe.StartsWith(cacheRoot + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
            {
                return Fail(3, "rejected_cache_path_escape", cacheExe, "本地缓存路径越界。");
            }

            string markerPath = Path.Combine(cacheVersionRoot, ".verified.sha256");
            if (IsCacheValid(cacheExe, markerPath, expectedSha, packageFormat))
            {
                WriteLog("cache_hit", cacheExe);
                targetExe = cacheExe;
                versionRoot = cacheVersionRoot;
                return 0;
            }

            if (string.IsNullOrEmpty(packageUrl))
            {
                return Fail(
                    4,
                    "exe_not_found",
                    preSyncedExe,
                    "未在远程应用节点找到安装包：\r\n" + preSyncedExe + "\r\n且门户未下发自动同步地址。请升级门户后端或在节点同步安装包。");
            }

            Uri parsedUri;
            if (!Uri.TryCreate(packageUrl, UriKind.Absolute, out parsedUri)
                || (parsedUri.Scheme != Uri.UriSchemeHttp && parsedUri.Scheme != Uri.UriSchemeHttps))
            {
                return Fail(2, "rejected_package_url", packageUrl, "安装包同步地址协议非法（仅允许 http/https）。");
            }

            if (string.IsNullOrEmpty(expectedSha))
            {
                return Fail(5, "missing_sha256_for_pull", packageUrl, "安全策略要求按需拉取安装包时必须提供 SHA-256 摘要。");
            }

            Directory.CreateDirectory(cacheRoot);
            string mutexName = @"Local\NercarPortalPkg_" + appCode + "_" + version.Replace('.', '_');
            bool lockTaken = false;
            using (Mutex mutex = new Mutex(false, mutexName))
            {
                try
                {
                    statusWindow.Show(
                        "正在准备仿真应用：" + appCode + " v" + version,
                        "正在从仿真平台同步安装包到本地缓存...",
                        false);
                    try
                    {
                        lockTaken = mutex.WaitOne(TimeSpan.FromMinutes(5));
                    }
                    catch (AbandonedMutexException)
                    {
                        lockTaken = true;
                    }
                    if (!lockTaken)
                    {
                        return Fail(6, "pull_lock_timeout", cacheVersionRoot, "等待其他会话同步同一安装包超时，请重试。");
                    }

                    if (IsCacheValid(cacheExe, markerPath, expectedSha, packageFormat))
                    {
                        WriteLog("cache_hit_after_lock", cacheExe);
                        targetExe = cacheExe;
                        versionRoot = cacheVersionRoot;
                        return 0;
                    }

                    return DownloadAndVerifyPackage(
                        parsedUri,
                        expectedSha,
                        packageFormat,
                        normalizedEntry,
                        cacheRoot,
                        cacheVersionRoot,
                        cacheExe,
                        markerPath,
                        statusWindow,
                        out targetExe,
                        out versionRoot);
                }
                finally
                {
                    if (lockTaken)
                    {
                        try { mutex.ReleaseMutex(); } catch { }
                    }
                }
            }
        }

        private static bool IsCacheValid(string cacheExe, string markerPath, string expectedSha, string packageFormat)
        {
            if (!File.Exists(cacheExe) || !File.Exists(markerPath))
            {
                return false;
            }
            try
            {
                string recorded = File.ReadAllText(markerPath, Encoding.UTF8).Trim();
                if (!string.IsNullOrEmpty(expectedSha))
                {
                    if (!string.Equals(recorded, expectedSha, StringComparison.OrdinalIgnoreCase))
                    {
                        return false;
                    }
                    if (packageFormat == "exe")
                    {
                        string actual = ComputeSha256(cacheExe);
                        return string.Equals(actual, expectedSha, StringComparison.OrdinalIgnoreCase);
                    }
                }
                return true;
            }
            catch
            {
                return false;
            }
        }

        private static int DownloadAndVerifyPackage(
            Uri packageUri,
            string expectedSha,
            string packageFormat,
            string normalizedEntry,
            string cacheRoot,
            string cacheVersionRoot,
            string cacheExe,
            string markerPath,
            LauncherStatusWindow statusWindow,
            out string targetExe,
            out string versionRoot)
        {
            targetExe = null;
            versionRoot = null;

            string downloadDir = Path.Combine(cacheRoot, "_downloads");
            Directory.CreateDirectory(downloadDir);
            string tempFile = Path.Combine(downloadDir, Guid.NewGuid().ToString("N") + ".part");
            string extractTempDir = Path.Combine(downloadDir, "ext_" + Guid.NewGuid().ToString("N"));

            try
            {
                WriteLog("pull_start", packageUri.GetLeftPart(UriPartial.Path));
                HttpWebRequest request = (HttpWebRequest)WebRequest.Create(packageUri);
                request.Method = "GET";
                request.Timeout = 30000;
                request.ReadWriteTimeout = 120000;
                request.Proxy = null;

                string actualSha;
                using (HttpWebResponse response = (HttpWebResponse)request.GetResponse())
                {
                    long totalBytes = response.ContentLength;
                    byte[] buffer = new byte[262144];
                    long received = 0;
                    DateTime started = DateTime.UtcNow;
                    DateTime lastUi = DateTime.MinValue;

                    using (Stream respStream = response.GetResponseStream())
                    using (FileStream fs = new FileStream(tempFile, FileMode.Create, FileAccess.Write, FileShare.None, 262144))
                    using (SHA256 sha = SHA256.Create())
                    {
                        int read;
                        while (respStream != null && (read = respStream.Read(buffer, 0, buffer.Length)) > 0)
                        {
                            fs.Write(buffer, 0, read);
                            sha.TransformBlock(buffer, 0, read, null, 0);
                            received += read;

                            DateTime now = DateTime.UtcNow;
                            if ((now - lastUi).TotalMilliseconds >= 150)
                            {
                                lastUi = now;
                                double secs = Math.Max(0.1, (now - started).TotalSeconds);
                                double mbps = (received / 1048576.0) / secs;
                                if (totalBytes > 0)
                                {
                                    int pct = (int)Math.Min(100, (received * 100L) / totalBytes);
                                    statusWindow.Update(
                                        string.Format(
                                            "正在同步安装包：{0}% ({1:F1} / {2:F1} MB · {3:F1} MB/s)",
                                            pct,
                                            received / 1048576.0,
                                            totalBytes / 1048576.0,
                                            mbps),
                                        pct);
                                }
                                else
                                {
                                    statusWindow.Update(
                                        string.Format("正在同步安装包：{0:F1} MB ({1:F1} MB/s)", received / 1048576.0, mbps),
                                        -1);
                                }
                            }
                        }
                        sha.TransformFinalBlock(new byte[0], 0, 0);
                        actualSha = BytesToHex(sha.Hash);
                    }
                }

                if (!string.Equals(actualSha, expectedSha, StringComparison.OrdinalIgnoreCase))
                {
                    return Fail(
                        5,
                        "pull_sha256_mismatch",
                        "expected=" + expectedSha + " actual=" + actualSha,
                        "下载的安装包 SHA-256 校验失败，已拦截执行。");
                }

                statusWindow.Update("SHA-256 校验通过，正在部署到本地缓存...", -1);
                if (packageFormat == "zip")
                {
                    SafeExtractZip(tempFile, extractTempDir);
                    string extractedEntry = Path.GetFullPath(Path.Combine(extractTempDir, normalizedEntry));
                    if (!extractedEntry.StartsWith(Path.GetFullPath(extractTempDir) + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)
                        || !File.Exists(extractedEntry))
                    {
                        return Fail(4, "zip_entry_missing", normalizedEntry, "压缩包解压后未找到指定入口程序：" + normalizedEntry);
                    }

                    TryDeleteDirectory(cacheVersionRoot);
                    Directory.CreateDirectory(Path.GetDirectoryName(cacheVersionRoot));
                    Directory.Move(extractTempDir, cacheVersionRoot);
                    File.WriteAllText(markerPath, expectedSha.ToLowerInvariant(), Encoding.UTF8);
                }
                else
                {
                    Directory.CreateDirectory(Path.GetDirectoryName(cacheExe));
                    if (File.Exists(cacheExe))
                    {
                        File.Delete(cacheExe);
                    }
                    File.Move(tempFile, cacheExe);
                    File.WriteAllText(markerPath, expectedSha.ToLowerInvariant(), Encoding.UTF8);
                }

                WriteLog("pull_ready", cacheExe);
                targetExe = cacheExe;
                versionRoot = cacheVersionRoot;
                return 0;
            }
            catch (WebException wex)
            {
                string detail = wex.Message;
                HttpWebResponse errResp = wex.Response as HttpWebResponse;
                if (errResp != null)
                {
                    detail = "HTTP " + (int)errResp.StatusCode + " " + errResp.StatusDescription;
                }
                return Fail(6, "pull_http_error", detail, "从仿真平台下载安装包失败（" + detail + "）。\r\n请检查应用节点到门户服务的网络连通性。");
            }
            catch (Exception ex)
            {
                return Fail(6, "pull_failed", ex.GetType().Name + ": " + ex.Message, "同步或解压安装包失败：" + ex.Message);
            }
            finally
            {
                try { if (File.Exists(tempFile)) File.Delete(tempFile); } catch { }
                TryDeleteDirectory(extractTempDir);
            }
        }

        private const int MaxZipEntries = 20000;
        private const long MaxZipTotalBytes = 4L * 1024L * 1024L * 1024L;

        private static void SafeExtractZip(string zipPath, string destinationDir)
        {
            string destRoot = Path.GetFullPath(destinationDir);
            Directory.CreateDirectory(destRoot);
            string destPrefix = destRoot.EndsWith(Path.DirectorySeparatorChar.ToString(), StringComparison.Ordinal)
                ? destRoot
                : destRoot + Path.DirectorySeparatorChar;

            int entryCount = 0;
            long totalExtracted = 0;
            byte[] buffer = new byte[65536];

            using (ZipArchive archive = ZipFile.OpenRead(zipPath))
            {
                foreach (ZipArchiveEntry entry in archive.Entries)
                {
                    entryCount++;
                    if (entryCount > MaxZipEntries)
                    {
                        throw new InvalidOperationException("压缩包文件数量超过安全上限（" + MaxZipEntries + "）。");
                    }
                    string rawName = entry.FullName ?? string.Empty;
                    if (rawName.IndexOf('\0') >= 0)
                    {
                        throw new InvalidOperationException("检测到非法压缩包文件名（包含空字节）。");
                    }
                    string rel = rawName.Replace('/', '\\').TrimStart('\\');
                    if (string.IsNullOrEmpty(rel))
                    {
                        continue;
                    }
                    if (rel.Contains("..") || Path.IsPathRooted(rel))
                    {
                        throw new InvalidOperationException("检测到非法压缩包路径（ZipSlip）：" + entry.FullName);
                    }
                    string targetPath = Path.GetFullPath(Path.Combine(destRoot, rel));
                    if (!targetPath.StartsWith(destPrefix, StringComparison.OrdinalIgnoreCase))
                    {
                        throw new InvalidOperationException("压缩包解压目标越界：" + entry.FullName);
                    }
                    if (rawName.EndsWith("/", StringComparison.Ordinal) || rawName.EndsWith("\\", StringComparison.Ordinal))
                    {
                        Directory.CreateDirectory(targetPath);
                        continue;
                    }
                    string parent = Path.GetDirectoryName(targetPath);
                    if (!string.IsNullOrEmpty(parent))
                    {
                        Directory.CreateDirectory(parent);
                    }
                    using (Stream src = entry.Open())
                    using (FileStream dst = new FileStream(targetPath, FileMode.Create, FileAccess.Write, FileShare.None, 65536))
                    {
                        int read;
                        while ((read = src.Read(buffer, 0, buffer.Length)) > 0)
                        {
                            totalExtracted += read;
                            if (totalExtracted > MaxZipTotalBytes)
                            {
                                throw new InvalidOperationException("压缩包解压总大小超过安全上限（4 GB）。");
                            }
                            dst.Write(buffer, 0, read);
                        }
                    }
                }
            }
        }

        private static bool HasVisibleWindowInJob(IntPtr jobHandle, Process directChild, uint selfPid)
        {
            try
            {
                directChild.Refresh();
                if (directChild.MainWindowHandle != IntPtr.Zero && IsWindowVisible(directChild.MainWindowHandle))
                {
                    return true;
                }
            }
            catch
            {
                // Ignore refresh race.
            }

            if (jobHandle == IntPtr.Zero)
            {
                return false;
            }

            bool found = false;
            EnumWindows(delegate(IntPtr hWnd, IntPtr lParam)
            {
                if (!IsWindowVisible(hWnd))
                {
                    return true;
                }
                uint pid;
                GetWindowThreadProcessId(hWnd, out pid);
                if (pid == 0 || pid == selfPid)
                {
                    return true;
                }
                IntPtr hProc = OpenProcess(ProcessQueryLimitedInformation, false, pid);
                if (hProc == IntPtr.Zero)
                {
                    return true;
                }
                try
                {
                    bool inJob;
                    if (IsProcessInJob(hProc, jobHandle, out inJob) && inJob)
                    {
                        found = true;
                        return false;
                    }
                }
                finally
                {
                    CloseHandle(hProc);
                }
                return true;
            }, IntPtr.Zero);
            return found;
        }

        private static int Fail(int exitCode, string eventName, string detail, string userMessage)
        {
            WriteLog(eventName, detail);
            ShowErrorDialog(userMessage);
            return exitCode;
        }

        private static void ShowErrorDialog(string message)
        {
            if (_headless)
            {
                return;
            }
            try
            {
                string logPath = Path.Combine(_stateRoot, "logs", "userapp-launcher.log");
                MessageBox.Show(
                    message + "\r\n\r\n诊断日志：" + logPath,
                    "Nercar 仿真应用启动失败",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error);
            }
            catch
            {
                // Never crash if interactive desktop is unavailable.
            }
        }

        private static Dictionary<string, string> ParseArguments(string[] args)
        {
            Dictionary<string, string> result = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            for (int i = 0; i < args.Length; i++)
            {
                string current = args[i];
                if (current.StartsWith("--", StringComparison.Ordinal) && i + 1 < args.Length)
                {
                    result[current.Substring(2)] = args[i + 1];
                    i++;
                }
            }
            return result;
        }

        private static IntPtr CreateKillOnCloseJob()
        {
            IntPtr job = CreateJobObject(IntPtr.Zero, null);
            if (job == IntPtr.Zero)
            {
                return IntPtr.Zero;
            }
            JOBOBJECT_EXTENDED_LIMIT_INFORMATION info = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
            info.BasicLimitInformation.LimitFlags = JobObjectLimitKillOnJobClose;
            int size = Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION));
            IntPtr ptr = Marshal.AllocHGlobal(size);
            try
            {
                Marshal.StructureToPtr(info, ptr, false);
                SetInformationJobObject(job, JobObjectExtendedLimitInformation, ptr, (uint)size);
            }
            finally
            {
                Marshal.FreeHGlobal(ptr);
            }
            return job;
        }

        private static string ComputeSha256(string filePath)
        {
            using (FileStream stream = File.OpenRead(filePath))
            using (SHA256 sha = SHA256.Create())
            {
                return BytesToHex(sha.ComputeHash(stream));
            }
        }

        private static string BytesToHex(byte[] hash)
        {
            StringBuilder sb = new StringBuilder(hash.Length * 2);
            for (int i = 0; i < hash.Length; i++)
            {
                sb.Append(hash[i].ToString("x2"));
            }
            return sb.ToString();
        }

        private static void CopyOutputsToUserSpace(string sourceDir, string destinationDir)
        {
            try
            {
                if (!Directory.Exists(sourceDir))
                {
                    return;
                }
                string workspaceDrive = Path.GetPathRoot(destinationDir);
                if (string.IsNullOrEmpty(workspaceDrive) || !Directory.Exists(workspaceDrive))
                {
                    return;
                }
                string[] files = Directory.GetFiles(sourceDir, "*", SearchOption.AllDirectories);
                if (files.Length == 0)
                {
                    return;
                }
                Directory.CreateDirectory(destinationDir);
                foreach (string file in files)
                {
                    string rel = file.Substring(sourceDir.Length).TrimStart(Path.DirectorySeparatorChar);
                    string target = Path.Combine(destinationDir, rel);
                    string targetParent = Path.GetDirectoryName(target);
                    if (!string.IsNullOrEmpty(targetParent))
                    {
                        Directory.CreateDirectory(targetParent);
                    }
                    File.Copy(file, target, true);
                }
            }
            catch (Exception ex)
            {
                WriteLog("output_sync_failed", ex.Message);
            }
        }

        private static void TryDeleteDirectory(string path)
        {
            try
            {
                if (Directory.Exists(path))
                {
                    Directory.Delete(path, true);
                }
            }
            catch
            {
                // Best effort cleanup for per-session temp directory.
            }
        }

        private static void WriteLog(string eventName, string detail)
        {
            try
            {
                string logDir = Path.Combine(_stateRoot, "logs");
                Directory.CreateDirectory(logDir);
                string line = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + " [" + eventName + "] " + detail + Environment.NewLine;
                File.AppendAllText(Path.Combine(logDir, "userapp-launcher.log"), line, Encoding.UTF8);
            }
            catch
            {
                // Never crash application startup due to logging failure.
            }
        }
    }
}
