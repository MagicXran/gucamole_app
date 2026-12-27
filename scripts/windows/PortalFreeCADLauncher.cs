#if FREECAD_PRESENT_LAB && (!PRESENT_RGB_LAB || !MANAGED_APP)
#error The isolated FreeCAD provider requires both MANAGED_APP and PRESENT_RGB_LAB.
#endif
using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

namespace NercarPortal
{
    internal static class PortalFreeCADLauncher
    {
        private const string TargetPath = @"\\tsclient\用户空间";
        private const string DriveName = "U:";
        private const string WorkingDirectory = @"U:\";
        private const string FreeCADPath = @"C:\Program Files\FreeCAD 1.1\bin\freecad.exe";
        private const string FreeCADCmdPath = @"C:\Program Files\FreeCAD 1.1\bin\FreeCADCmd.exe";
        private const int WaitSeconds = 60;
        private const int ResourceTypeDisk = 1;
        private const int NoError = 0;
        private const int ErrorMoreData = 234;
        private const int ErrorNotConnected = 2250;
        private static bool mappingCreated;
        private static Process streamWorker;
#if SUPERVISED_RECLAIM
        private const int ReclaimExitCode = 0x5244;
        private static bool HasActiveJobProcesses(Process application)
        {
#if DISPOSABLE_JOB
            if (ownedJob != null && !ownedJob.IsInvalid)
            {
                JOBOBJECT_BASIC_ACCOUNTING_INFORMATION info;
                if (QueryInformationJobObject(
                    ownedJob,
                    1,
                    out info,
                    Marshal.SizeOf(typeof(JOBOBJECT_BASIC_ACCOUNTING_INFORMATION)),
                    IntPtr.Zero))
                {
                    return info.ActiveProcesses > 0;
                }
            }
#endif
            application.Refresh();
            return !application.HasExited;
        }

        private static bool WaitForJobExit(Process application, int timeoutMs)
        {
            var timer = Stopwatch.StartNew();
            while (timer.ElapsedMilliseconds < timeoutMs)
            {
                if (!HasActiveJobProcesses(application)) return true;
                Thread.Sleep(200);
            }
            return !HasActiveJobProcesses(application);
        }

        private static string lastSentJobPids = "";

        private static void PublishJobPids()
        {
#if DISPOSABLE_JOB
            if (ownedJob == null || ownedJob.IsInvalid || streamWorker == null || streamWorker.HasExited) return;
            const int maxPids = 128;
            int headerBytes = 8; // NumberOfAssignedProcesses (u32) + NumberOfProcessIdsInList (u32)
            int bufBytes = headerBytes + maxPids * IntPtr.Size;
            IntPtr buf = Marshal.AllocHGlobal(bufBytes);
            try
            {
                if (!QueryInformationJobObject(ownedJob, 3, buf, bufBytes, IntPtr.Zero)) return;
                int count = Marshal.ReadInt32(buf, 4);
                if (count < 0) count = 0;
                if (count > maxPids) count = maxPids;
                long[] pids = new long[count];
                for (int i = 0; i < count; i++)
                {
                    pids[i] = Marshal.ReadIntPtr(buf, headerBytes + i * IntPtr.Size).ToInt64();
                }
                Array.Sort(pids);
                StringBuilder sb = new StringBuilder("owned_pids:");
                for (int i = 0; i < pids.Length; i++)
                {
                    if (pids[i] <= 0) continue;
                    if (sb.Length > "owned_pids:".Length) sb.Append(',');
                    sb.Append(pids[i]);
                }
                string msg = sb.ToString();
                if (msg == lastSentJobPids) return;
                lastSentJobPids = msg;
                streamWorker.StandardInput.WriteLine(msg);
                streamWorker.StandardInput.Flush();
            }
            catch (IOException) { }
            catch (InvalidOperationException) { }
            finally { Marshal.FreeHGlobal(buf); }
#endif
        }

        private static void WaitForManagedExit(Process application)
        {
            bool rootExitedLogged = false;
            PublishJobPids();
            while (HasActiveJobProcesses(application))
            {
                PublishJobPids();
                if (application.HasExited && !rootExitedLogged)
                {
                    rootExitedLogged = true;
                    // Launcher/splash process handed off to a child in the same job (e.g. Fluent Launcher -> cx2220).
                    WriteLog("child_handoff_alive", "root_exit_code=" + application.ExitCode);
                }
                if (streamWorker != null && streamWorker.HasExited)
                {
                    if (streamWorker.ExitCode != ReclaimExitCode) break;
                    bool requested = false;
                    application.Refresh();
                    if (!application.HasExited)
                    {
                        try { requested = application.CloseMainWindow(); }
                        catch (InvalidOperationException) { }
                    }
                    WriteLog("managed_close_requested", "accepted=" + requested);
                    if (!WaitForJobExit(application, requested ? 8000 : 1500))
                    {
#if DISPOSABLE_JOB
                        if (ownedJob != null && !ownedJob.IsInvalid)
                        {
                            if (!TerminateJobObject(ownedJob, 1))
                                WriteLog("managed_job_cleanup_failed", "win32=" + Marshal.GetLastWin32Error());
                            else
                                WriteLog("managed_job_terminated", "ok=" + WaitForJobExit(application, 3000));
                        }
#else
                        WriteLog("managed_close_pending", "document or solver still open");
#endif
                    }
                    break;
                }
                Thread.Sleep(250);
            }
            WaitForJobExit(application, 1000);
        }
#endif
#if DISPOSABLE_JOB
        // Unnamed non-inheritable job. Never attach by name or PID and never set
        // KILL_ON_JOB_CLOSE: a launcher crash is not an explicit termination.
        private static Microsoft.Win32.SafeHandles.SafeFileHandle ownedJob;
        [StructLayout(LayoutKind.Sequential)]
        private struct JOBOBJECT_BASIC_ACCOUNTING_INFORMATION
        {
            public long TotalUserTime;
            public long TotalKernelTime;
            public long ThisPeriodTotalUserTime;
            public long ThisPeriodTotalKernelTime;
            public uint TotalPageFaultCount;
            public uint TotalProcesses;
            public uint ActiveProcesses;
            public uint TotalTerminatedProcesses;
        }
        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        private static extern Microsoft.Win32.SafeHandles.SafeFileHandle CreateJobObject(IntPtr attr, string name);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool AssignProcessToJobObject(Microsoft.Win32.SafeHandles.SafeFileHandle job, IntPtr process);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool QueryInformationJobObject(
            Microsoft.Win32.SafeHandles.SafeFileHandle job,
            int infoClass,
            out JOBOBJECT_BASIC_ACCOUNTING_INFORMATION info,
            int infoLength,
            IntPtr returnLength);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool QueryInformationJobObject(
            Microsoft.Win32.SafeHandles.SafeFileHandle job,
            int infoClass,
            IntPtr info,
            int infoLength,
            IntPtr returnLength);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool TerminateJobObject(Microsoft.Win32.SafeHandles.SafeFileHandle job, uint code);
#endif

        private static string sessionWorkDir;

        private static string EnsureLocalWorkDir()
        {
            if (!string.IsNullOrEmpty(sessionWorkDir)) return sessionWorkDir;
            int sid = Process.GetCurrentProcess().SessionId;
            string baseRoot = Directory.Exists(@"D:\")
                ? @"D:\PortalWork"
                : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"NercarPortal\Work");
            string dir = Path.Combine(baseRoot, "sid_" + sid + "_" + Process.GetCurrentProcess().Id);
            string tempDir = Path.Combine(dir, "Temp");
            Directory.CreateDirectory(tempDir);
            sessionWorkDir = dir;
            return dir;
        }

        private static void CleanupLocalWorkDir()
        {
            if (string.IsNullOrEmpty(sessionWorkDir)) return;
            try
            {
                string tempDir = Path.Combine(sessionWorkDir, "Temp");
                if (Directory.Exists(tempDir)) Directory.Delete(tempDir, true);
                if (Directory.Exists(sessionWorkDir) && Directory.GetFileSystemEntries(sessionWorkDir).Length == 0)
                    Directory.Delete(sessionWorkDir, false);
            }
            catch { }
        }

        private static string MesaThreadCount()
        {
            const string path = @"C:\ProgramData\NercarPortal\stream-mesa-threads.txt";
            int limit = Math.Max(1, Environment.ProcessorCount - 2);
            if (File.Exists(path))
            {
                int requested;
                if (int.TryParse(File.ReadAllText(path).Trim(), out requested) && requested > 0)
                    return Math.Min(requested, limit).ToString();
                WriteLog("invalid_mesa_threads", "using dynamic quota");
            }
            int active = 1;
            try { active = Math.Max(1, Process.GetProcessesByName("portal-stream-agent").Length + 1); }
            catch { active = 1; }
            int dynamicQuota = Math.Max(2, Math.Min(6, limit / active));
            return Math.Min(dynamicQuota, limit).ToString();
        }

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct NetResource
        {
            public int Scope;
            public int Type;
            public int DisplayType;
            public int Usage;
            public string LocalName;
            public string RemoteName;
            public string Comment;
            public string Provider;
        }

        [DllImport("mpr.dll", CharSet = CharSet.Unicode)]
        private static extern int WNetAddConnection2(
            ref NetResource netResource,
            string password,
            string username,
            int flags);

        [DllImport("mpr.dll", CharSet = CharSet.Unicode)]
        private static extern int WNetCancelConnection2(
            string name,
            int flags,
            bool force);

        [DllImport("mpr.dll", CharSet = CharSet.Unicode)]
        private static extern int WNetGetConnection(
            string localName,
            StringBuilder remoteName,
            ref int length);

        [STAThread]
        private static int Main(string[] args)
        {
            if (args.Length != 0)
            {
                WriteLog("rejected_args", "count=" + args.Length);
                return 2;
            }

            try
            {
                WriteLog("start", string.Empty);
                if (!WaitForTarget())
                {
                    WriteLog("target_unavailable", TargetPath);
                    return 3;
                }

                PrepareMapping();
                string localWork = EnsureLocalWorkDir();
                string localTemp = Path.Combine(localWork, "Temp");
#if MANAGED_APP
                ProcessStartInfo startInfo = new ProcessStartInfo
                {
                    FileName = PublishedApplication.Executable,
                    WorkingDirectory = localWork,
                    UseShellExecute = false
                };
#else
                SetFreeCADOpenSavePath();

                ProcessStartInfo startInfo = new ProcessStartInfo
                {
                    FileName = FreeCADPath,
                    WorkingDirectory = localWork,
                    UseShellExecute = false
                };
                startInfo.EnvironmentVariables["GALLIUM_DRIVER"] = "llvmpipe";
                startInfo.EnvironmentVariables["LP_NUM_THREADS"] = MesaThreadCount();
                WriteLog("mesa_threads", startInfo.EnvironmentVariables["LP_NUM_THREADS"]);
#endif
                // Isolate TEMP/TMP and WorkingDirectory onto fast local storage so U:\ never
                // triggers RDPDR DLL/icon probe storms or same-account temp collisions.
                startInfo.EnvironmentVariables["TEMP"] = localTemp;
                startInfo.EnvironmentVariables["TMP"] = localTemp;
                WriteLog("local_workdir", localWork);
#if PRESENT_RGB_LAB
                // Dedicated isolated build only. A compatible in-process producer
                // must already be installed in this copy of the published app.
                PreparePresentLab(startInfo);
#if FREECAD_PRESENT_LAB
                ConfigureFreeCadProvider(startInfo);
#endif
#endif
                Process process = Process.Start(startInfo);
                if (process == null)
                {
                    throw new InvalidOperationException("Published application process was not created.");
                }

                WriteLog("child_started", "pid=" + process.Id);
#if DISPOSABLE_JOB
                ownedJob = CreateJobObject(IntPtr.Zero, null);
                if (ownedJob.IsInvalid || !AssignProcessToJobObject(ownedJob, process.Handle))
                {
                    WriteLog("managed_job_unavailable", "win32=" + Marshal.GetLastWin32Error());
                    ownedJob.Dispose();
                    ownedJob = null;
                }
#endif
#if PRESENT_RGB_LAB
                // Only the disposable copy just created here may be reclaimed.
                try { StartStreamWorker(process); }
                catch
                {
                    if (!process.HasExited)
                    {
                        process.CloseMainWindow();
                        if (!process.WaitForExit(3000)) process.Kill();
                    }
                    throw;
                }
#else
                StartStreamWorker(process);
#endif
#if SUPERVISED_RECLAIM
                WaitForManagedExit(process);
#else
                process.WaitForExit();
#endif
                int appExitCode = process.HasExited ? process.ExitCode : 0;
                WriteLog("child_exited", "exit_code=" + appExitCode);
                if (appExitCode == 0 && streamWorker != null && !streamWorker.HasExited)
                {
                    try
                    {
                        streamWorker.StandardInput.WriteLine("application_exited");
                        streamWorker.StandardInput.Close();
                        if (!streamWorker.WaitForExit(1500)) WriteLog("worker_exit_timeout", "");
                    }
                    catch (IOException exception) { WriteLog("worker_exit_pipe_failed", exception.Message); }
                }
                return appExitCode;
            }
            catch (Exception exception)
            {
                WriteLog("failed", exception.GetType().Name + ": " + exception.Message);
                return 1;
            }
            finally
            {
                if (streamWorker != null)
                {
                    try { if (!streamWorker.HasExited) streamWorker.Kill(); }
                    catch (Exception exception) { WriteLog("worker_cleanup_failed", exception.GetType().Name); }
                    streamWorker.Dispose();
                }
#if DISPOSABLE_JOB
                if (ownedJob != null) ownedJob.Dispose();
#endif
                CleanupMapping();
                CleanupLocalWorkDir();
            }
        }

#if PRESENT_RGB_LAB
#if FREECAD_PRESENT_LAB
        internal static string LabRequestDirectory(string alias)
        {
            if (String.Equals(alias, "portal-freecad", StringComparison.Ordinal)
                || !System.Text.RegularExpressions.Regex.IsMatch(alias, @"\Aportal-[a-z0-9][a-z0-9-]{0,47}\z"))
                throw new InvalidOperationException("Expected a dedicated portal lab alias.");
            return Path.Combine(WorkingDirectory, ".portal-stream", alias);
        }

        internal static void ConfigureFreeCadProvider(ProcessStartInfo app)
        {
            // Only a dedicated application copy can opt in. Never look for
            // executable content in the user's working directory or request.
            string expected = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, @"FreeCAD-lab\bin\FreeCAD.exe");
            LabRequestDirectory(PublishedApplication.Alias);
            if (!String.Equals(app.FileName, expected, StringComparison.OrdinalIgnoreCase)
                || !File.Exists(expected) || app.UseShellExecute
                || app.Arguments.Length != 0 || app.EnvironmentVariables.ContainsKey("PDE_FREECAD_TEST")
                || app.EnvironmentVariables.ContainsKey("PDE_RGB_REPLAY")
                || app.EnvironmentVariables.ContainsKey("PORTAL_CPU_TEST_DIR"))
                throw new InvalidOperationException("Expected an isolated live FreeCAD launch.");
            string bin = Path.GetDirectoryName(app.FileName);
            foreach (string file in new[] { "portal_present.FCMacro", "qt_present_lab.py", "libgallium_wgl.dll", "opengl32.dll" })
                if (!File.Exists(Path.Combine(bin, file)))
                    throw new InvalidOperationException("Missing isolated provider component: " + file);
            // Loading the publisher's DLL alone does not select Qt's OpenGL implementation.
            app.EnvironmentVariables["QT_OPENGL_DLL"] = Path.Combine(bin, "opengl32.dll");
            app.Arguments = "\"" + Path.Combine(bin, "portal_present.FCMacro") + "\"";
        }
#endif
        internal static void PreparePresentLab(ProcessStartInfo app)
        {
            app.EnvironmentVariables["PORTAL_PRESENT_LAB"] = Guid.NewGuid().ToString("N");
            app.EnvironmentVariables["GALLIUM_DRIVER"] = "d3d12";
            app.EnvironmentVariables["LIBGL_ALWAYS_SOFTWARE"] = "1";
            app.EnvironmentVariables["D3D_ALWAYS_SOFTWARE"] = "1";
            app.EnvironmentVariables["QT_ENABLE_HIGHDPI_SCALING"] = "0";
        }

        internal static void WaitForPresentLab(Process application, int timeoutMs)
        {
            string id = application.StartInfo.EnvironmentVariables["PORTAL_PRESENT_LAB"];
            var timer = Stopwatch.StartNew();
            while (timer.ElapsedMilliseconds < timeoutMs && !application.HasExited)
            {
                EventWaitHandle ready;
                if (!EventWaitHandle.TryOpenExisting(@"Local\PortalPresent-" + id + "-ready", out ready))
                {
                    Thread.Sleep(50);
                    continue;
                }
                using (ready)
                {
                    if (!ready.WaitOne(50)) continue;
                    // Restore the first notification for the actual reader, even for an idle app.
                    if (ready.Set() && !application.HasExited) return;
                    break;
                }
            }
            throw new InvalidOperationException("No live application frame available.");
        }

        internal static void BindPresentLab(ProcessStartInfo worker, ProcessStartInfo app)
        {
            string id = app.EnvironmentVariables["PORTAL_PRESENT_LAB"];
            if (id == null || !System.Text.RegularExpressions.Regex.IsMatch(id, @"\A[0-9a-f]{32}\z"))
                throw new InvalidOperationException("Missing application frame provider ID.");
            var env = worker.EnvironmentVariables;
            if (env.ContainsKey("PDE_RGB_REPLAY"))
                throw new InvalidOperationException("A live session cannot use replay.");
            env["PORTAL_PRESENT_LAB"] = id;
#if HYBRID_PRESENT
            env["PORTAL_STREAM_HYBRID_RGB"] = "1";
            env["PORTAL_STREAM_PARALLEL_H264"] = "1";
            env["PORTAL_STREAM_LOCK_RESOLUTION"] = "1";
            env["PORTAL_STREAM_MOTION_QP"] = "28";
            env["PORTAL_STREAM_MOTION_IDR_SECONDS"] = "6";
            env["PORTAL_STREAM_PRINT_FULL"] = "0";
#else
            env["PORTAL_STREAM_REQUIRE_PRESENT_V2"] = "1";
            env["PORTAL_STREAM_RGB"] = "1";
            env["PORTAL_STREAM_RGB_CAPTURE"] = "window";
            env["PORTAL_STREAM_RGB_REFERENCE"] = "0";
            env["PORTAL_STREAM_RGB_PATHS"] = "1";
            env["PORTAL_STREAM_PRINT_FULL"] = "0";
            env["PDE_RGB_MASK"] = "1";
            env["PDE_RGB_RECEIPT"] = "1";
            env["PDE_RGB_MASK_FAST"] = "1";
            env["PDE_RGB_PRESENT_EVENTS"] = "1";
#endif
        }
#endif

        internal static void ConfigureRgb(ProcessStartInfo worker, string root)
        {
            string file = Path.Combine(root, "stream-rgb-aliases.txt");
            if (!File.Exists(file)) return; // Preserve the existing environment when unmanaged.
#if MANAGED_APP
            const string alias = PublishedApplication.Alias;
#else
            const string alias = "portal-freecad";
#endif
            worker.EnvironmentVariables["PORTAL_STREAM_RGB"] = "0";
            try
            {
                foreach (string line in File.ReadAllLines(file))
                {
                    if (String.Equals(line, alias, StringComparison.Ordinal))
                    {
                        string profileFile = Path.Combine(root, "stream-rgb-profile.txt");
                        if (File.Exists(profileFile))
                        {
                            string profile = File.ReadAllText(profileFile).Trim();
                            if (profile != "inherit")
                            {
                                if (profile != "lan-gdi-full" && profile != "lan-wgc" && profile != "lan-wgc-rect")
                                {
                                    WriteLog("rgb_profile_invalid", "using H.264");
                                    return;
                                }
                                worker.EnvironmentVariables["PORTAL_STREAM_RGB_CAPTURE"] =
                                    profile == "lan-gdi-full" ? "window" : "wgc";
                                worker.EnvironmentVariables["PORTAL_STREAM_RGB_REFERENCE"] = "1";
                                worker.EnvironmentVariables["PORTAL_STREAM_RGB_PATHS"] = "2";
                                worker.EnvironmentVariables["PORTAL_STREAM_RECTANGULAR_CLIENT"] =
                                    profile == "lan-wgc-rect" ? "1" : "0";
                                worker.EnvironmentVariables["PORTAL_STREAM_PRINT_FULL"] =
                                    profile == "lan-gdi-full" ? "1" : "0";
                            }
                        }
                        worker.EnvironmentVariables["PORTAL_STREAM_RGB"] = "1";
                        break;
                    }
                }
            }
            catch (IOException) { WriteLog("rgb_config_unavailable", "using H.264"); }
            catch (UnauthorizedAccessException) { WriteLog("rgb_config_unavailable", "using H.264"); }
        }

        private static void StartStreamWorker(Process application)
        {
#if FREECAD_PRESENT_LAB
            string root = AppDomain.CurrentDomain.BaseDirectory;
#else
            const string root = @"C:\ProgramData\NercarPortal";
#endif
            string config = Path.Combine(root, "stream-portal-url.txt");
            string executable = Path.Combine(root, "portal-stream-agent.exe");
#if FREECAD_PRESENT_LAB
            string directory = LabRequestDirectory(PublishedApplication.Alias);
#else
            string directory = Path.Combine(WorkingDirectory, ".portal-stream");
#if MANAGED_APP
            directory = Path.Combine(directory, PublishedApplication.Alias);
#endif
#endif
            WriteLog("worker_prerequisites", "config=" + File.Exists(config) + " exe=" + File.Exists(executable) + " requests=" + Directory.Exists(directory));
            if (!File.Exists(config) || !File.Exists(executable) || !Directory.Exists(directory))
            {
#if PRESENT_RGB_LAB
                throw new InvalidOperationException("Required RGB worker or request directory unavailable.");
#else
                return;
#endif
            }
            Uri portal;
            if (!Uri.TryCreate(File.ReadAllText(config).Trim(), UriKind.Absolute, out portal)
                || (portal.Scheme != "ws" && portal.Scheme != "wss"))
                throw new InvalidOperationException("Invalid managed stream portal URL.");
            string[] requests = Directory.GetFiles(directory, "*.request");
            WriteLog("worker_requests", "count=" + requests.Length);
            foreach (string request in requests)
            {
                string claimed = request + ".claimed";
                try { File.Move(request, claimed); }
                catch (IOException) { continue; }
                try
                {
                    string[] lines = File.ReadAllLines(claimed);
                    Guid session;
                    long expiry;
                    long now = (long)(DateTime.UtcNow - new DateTime(1970, 1, 1)).TotalSeconds;
                    if (lines.Length != 3 || !Guid.TryParse(lines[0], out session)
                        || !long.TryParse(lines[2], out expiry) || expiry <= now || expiry > now + 310
                        || !System.Text.RegularExpressions.Regex.IsMatch(lines[1], @"^[A-Za-z0-9_.-]+$"))
                    {
                        WriteLog("worker_request_invalid", "lines=" + lines.Length + " now=" + now);
                        continue;
                    }
                    // Do not block up to 30 s waiting for a wrapper launcher's MainWindowHandle (often 0).
                    // Start stream-agent immediately and stream splash/progress windows right away.
                    string sid = session.ToString();
                    ProcessStartInfo worker = new ProcessStartInfo
                    {
                        FileName = executable,
                        WorkingDirectory = root,
                        UseShellExecute = false,
                        CreateNoWindow = true,
                        RedirectStandardInput = true,
                        RedirectStandardOutput = true,
                        RedirectStandardError = true,
                        Arguments = "--portal-url " + portal.GetLeftPart(UriPartial.Authority)
                            + " --session-id " + sid + " --agent-id session_" + sid
                            + " --target-pid " + application.Id
                    };
                    worker.EnvironmentVariables["WEBRTC_AGENT_WS_TOKEN"] = lines[1];
                    worker.EnvironmentVariables["RUST_LOG"] = "info,dtls=error,webrtc_mdns=error";
                    worker.EnvironmentVariables["NO_COLOR"] = "1";
                    worker.EnvironmentVariables["PORTAL_STREAM_ADAPTIVE"] = "1";
                    worker.EnvironmentVariables["PORTAL_STREAM_EXIT_PIPE"] = "1";
#if SUPERVISED_RECLAIM
                    worker.EnvironmentVariables["PORTAL_STREAM_RECLAIM"] = sid + ":" + application.Id;
#endif
#if PRESENT_RGB_LAB
                    BindPresentLab(worker, application.StartInfo);
                    WaitForPresentLab(application, 30000);
#else
                    worker.EnvironmentVariables["PORTAL_STREAM_HYBRID_RGB"] = "1";
                    worker.EnvironmentVariables["PORTAL_STREAM_PARALLEL_H264"] = "1";
                    worker.EnvironmentVariables["PORTAL_STREAM_LOCK_RESOLUTION"] = "1";
                    worker.EnvironmentVariables["PORTAL_STREAM_MOTION_QP"] = "28";
                    worker.EnvironmentVariables["PORTAL_STREAM_MOTION_IDR_SECONDS"] = "6";
                    worker.EnvironmentVariables["PORTAL_STREAM_INCLUDE_CHILDREN"] = "1";
                    ConfigureRgb(worker, root);
#endif
                    ApplyOptionalWorkerSetting(worker, @"C:\ProgramData\NercarPortal\stream-hybrid-rgb.txt", "PORTAL_STREAM_HYBRID_RGB");
                    ApplyOptionalWorkerSetting(worker, @"C:\ProgramData\NercarPortal\stream-max-bitrate-kbps.txt", "PORTAL_STREAM_MAX_BITRATE_KBPS");
                    ApplyOptionalWorkerSetting(worker, @"C:\ProgramData\NercarPortal\stream-rtp-pace-mbps.txt", "PORTAL_STREAM_RTP_PACE_MBPS");
                    ApplyOptionalWorkerSetting(worker, @"C:\ProgramData\NercarPortal\stream-rc-skip-frames.txt", "PORTAL_STREAM_RC_SKIP_FRAMES");
                    ApplyOptionalWorkerSetting(worker, @"C:\ProgramData\NercarPortal\stream-motion-qp.txt", "PORTAL_STREAM_MOTION_QP");
                    ApplyOptionalWorkerSetting(worker, @"C:\ProgramData\NercarPortal\stream-max-slice-len.txt", "PORTAL_STREAM_MAX_SLICE_LEN");
                    ApplyOptionalWorkerSetting(worker, @"C:\ProgramData\NercarPortal\stream-idle-p-ms.txt", "PORTAL_STREAM_IDLE_P_MS");
                    ApplyOptionalWorkerSetting(worker, @"C:\ProgramData\NercarPortal\stream-auto-capture.txt", "PORTAL_STREAM_AUTO_CAPTURE");
                    ApplyOptionalWorkerSetting(worker, @"C:\ProgramData\NercarPortal\stream-capture.txt", "PORTAL_STREAM_CAPTURE");
                    ApplyOptionalWorkerSetting(worker, @"C:\ProgramData\NercarPortal\stream-max-fps.txt", "PORTAL_STREAM_MAX_FPS");
                    ApplyOptionalWorkerSetting(worker, @"C:\ProgramData\NercarPortal\stream-deblocking.txt", "PORTAL_STREAM_DEBLOCKING");
                    ApplyOptionalWorkerSetting(worker, @"C:\ProgramData\NercarPortal\stream-usage.txt", "PORTAL_STREAM_USAGE");
                    ApplyOptionalWorkerSetting(worker, @"C:\ProgramData\NercarPortal\stream-tiles.txt", "PORTAL_STREAM_TILES");
                    ApplyOptionalWorkerSetting(worker, @"C:\ProgramData\NercarPortal\stream-idle-backoff.txt", "PORTAL_STREAM_IDLE_BACKOFF");
                    ApplyOptionalWorkerSetting(worker, @"C:\ProgramData\NercarPortal\stream-fixed-slices.txt", "PORTAL_STREAM_FIXED_SLICES");
                    ApplyOptionalWorkerSetting(worker, @"C:\ProgramData\NercarPortal\stream-profile.txt", "PORTAL_STREAM_PROFILE");
                    streamWorker = new Process { StartInfo = worker };
                    streamWorker.OutputDataReceived += delegate(object sender, DataReceivedEventArgs output)
                    {
                        if (output.Data == null) return;
#if PRESENT_RGB_LAB
                        // Do not open a log file for each per-frame benchmark counter.
                        if (output.Data.StartsWith("PDE-", StringComparison.Ordinal)) return;
#endif
                        WriteLog("worker_output", output.Data);
                    };
                    streamWorker.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs output)
                    { if (output.Data != null) WriteLog("worker_error", output.Data); };
                    streamWorker.Start();
                    streamWorker.BeginOutputReadLine();
                    streamWorker.BeginErrorReadLine();
#if SUPERVISED_RECLAIM && DISPOSABLE_JOB
                    PublishJobPids();
#endif
                    WriteLog("worker_started", "app_pid=" + application.Id + " worker_pid=" + streamWorker.Id);
                    return;
                }
                finally { File.Delete(claimed); }
            }
#if PRESENT_RGB_LAB
            throw new InvalidOperationException("No valid scoped RGB request.");
#endif
        }

        private static bool WaitForTarget()
        {
            int maxAttempts = WaitSeconds * 1000 / 150;
            for (int attempt = 0; attempt < maxAttempts; attempt++)
            {
                if (Directory.Exists(TargetPath))
                {
                    return true;
                }
                Thread.Sleep(150);
            }
            return false;
        }

        private static void MapUserSpace()
        {
            NetResource resource = new NetResource
            {
                Type = ResourceTypeDisk,
                LocalName = DriveName,
                RemoteName = TargetPath
            };
            int result = WNetAddConnection2(ref resource, null, null, 0);
            if (result != NoError)
            {
                throw new InvalidOperationException("WNetAddConnection2 failed with code " + result + ".");
            }
            mappingCreated = true;
            if (!Directory.Exists(WorkingDirectory))
            {
                throw new DirectoryNotFoundException("Mapped user-space drive is unavailable.");
            }
            WriteLog("mapped", DriveName + " -> " + TargetPath);
        }

        private static void PrepareMapping()
        {
            string existingTarget = GetMappedTarget();
            if (existingTarget != null)
            {
                if (!string.Equals(existingTarget, TargetPath, StringComparison.OrdinalIgnoreCase))
                {
                    throw new InvalidOperationException(
                        "U: is already mapped to another target: " + existingTarget);
                }
                if (!Directory.Exists(WorkingDirectory))
                {
                    throw new DirectoryNotFoundException("Existing user-space drive is unavailable.");
                }
                WriteLog("mapping_reused", DriveName + " -> " + TargetPath);
                return;
            }
            MapUserSpace();
        }

        private static string GetMappedTarget()
        {
            int length = 512;
            StringBuilder remoteName = new StringBuilder(length);
            int result = WNetGetConnection(DriveName, remoteName, ref length);
            if (result == ErrorNotConnected)
            {
                return null;
            }
            if (result == ErrorMoreData)
            {
                remoteName = new StringBuilder(length);
                result = WNetGetConnection(DriveName, remoteName, ref length);
            }
            if (result != NoError)
            {
                throw new InvalidOperationException("WNetGetConnection failed with code " + result + ".");
            }
            return remoteName.ToString();
        }

        private static void CleanupMapping()
        {
            if (!mappingCreated)
            {
                return;
            }
            int result = WNetCancelConnection2(DriveName, 0, true);
            mappingCreated = false;
            if (result != NoError && result != ErrorNotConnected)
            {
                WriteLog("mapping_cleanup_failed", "code=" + result);
            }
        }

        private static void SetFreeCADOpenSavePath()
        {
            if (!File.Exists(FreeCADCmdPath))
            {
                throw new FileNotFoundException("FreeCADCmd was not found.", FreeCADCmdPath);
            }

            string root = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "NercarPortal");
            Directory.CreateDirectory(root);
            string scriptPath = Path.Combine(root, "set-freecad-open-save-path-s" + Process.GetCurrentProcess().SessionId + ".py");
            const string source =
                "import FreeCAD\n" +
                "FreeCAD.ParamGet('User parameter:BaseApp/Preferences/General').SetString('FileOpenSavePath', 'U:/')\n" +
                "FreeCAD.ParamGet('User parameter:BaseApp/Preferences/Dialog').SetBool('DontUseNativeDialog', True)\n" +
                "FreeCAD.ParamGet('User parameter:BaseApp/Preferences/View').SetInt('RenderCache', 1)\n";
            File.WriteAllText(scriptPath, source, new System.Text.UTF8Encoding(false));

            try
            {
                ProcessStartInfo startInfo = new ProcessStartInfo
                {
                    FileName = FreeCADCmdPath,
                    Arguments = QuoteArgument(scriptPath),
                    WorkingDirectory = EnsureLocalWorkDir(),
                    UseShellExecute = false,
                    CreateNoWindow = true
                };
                startInfo.EnvironmentVariables["GALLIUM_DRIVER"] = "llvmpipe";
                startInfo.EnvironmentVariables["LP_NUM_THREADS"] = MesaThreadCount();
                Process process = Process.Start(startInfo);
                if (process == null)
                {
                    throw new InvalidOperationException("FreeCADCmd process was not created.");
                }
                process.WaitForExit();
                if (process.ExitCode != 0)
                {
                    throw new InvalidOperationException("FreeCADCmd failed with code " + process.ExitCode + ".");
                }
                WriteLog("freecad_path_set", "U:/");
            }
            finally
            {
                if (File.Exists(scriptPath))
                {
                    File.Delete(scriptPath);
                }
            }
        }

        private static void ApplyOptionalWorkerSetting(ProcessStartInfo worker, string path, string envName)
        {
            try
            {
                if (!File.Exists(path)) return;
                string value = File.ReadAllText(path).Trim();
                if (value.Length > 0 && value.Length <= 32)
                    worker.EnvironmentVariables[envName] = value;
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }

        private static string QuoteArgument(string value)
        {
            return "\"" + value.Replace("\"", "\\\"") + "\"";
        }

        private static void WriteLog(string stage, string detail)
        {
            try
            {
                string root = Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                    "NercarPortal");
                Directory.CreateDirectory(root);
                int sessionId = Process.GetCurrentProcess().SessionId;
#if MANAGED_APP
                string path = Path.Combine(root, PublishedApplication.Alias + "-s" + sessionId + "-launcher.log");
#else
                string path = Path.Combine(root, "portal-freecad-s" + sessionId + "-launcher.log");
#endif
                string safeDetail = (detail ?? string.Empty).Replace('\r', ' ').Replace('\n', ' ');
                string line = string.Format(
                    "{0:o} session={1} stage={2} detail={3}{4}",
                    DateTimeOffset.Now,
                    sessionId,
                    stage,
                    safeDetail,
                    Environment.NewLine);
                File.AppendAllText(path, line, new System.Text.UTF8Encoding(false));
            }
            catch
            {
                // 日志失败不覆盖 Launcher 的原始退出结果。
            }
        }
    }
}
