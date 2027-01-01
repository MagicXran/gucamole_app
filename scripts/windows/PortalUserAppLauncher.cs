using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

namespace NercarPortal
{
    internal static class PortalUserAppLauncher
    {
        private const string DefaultAppsRoot = @"C:\PortalUserApps";
        private const string DefaultStateRoot = @"C:\ProgramData\NercarPortal";
        private const uint JobObjectLimitKillOnJobClose = 0x2000;
        private const int JobObjectExtendedLimitInformation = 9;
        private const uint CtrlBreakEvent = 1;

        private static readonly Regex AppCodeRegex = new Regex(@"^[a-z0-9][a-z0-9-]{1,47}$", RegexOptions.Compiled);
        private static readonly Regex SemverRegex = new Regex(@"^\d+\.\d+\.\d+(-[A-Za-z0-9.]+)?$", RegexOptions.Compiled);
        private static readonly Regex ForbiddenArgsRegex = new Regex(@"[\r\n&|<>^%`;]", RegexOptions.Compiled);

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
        private static extern bool TerminateJobObject(IntPtr hJob, uint uExitCode);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool CloseHandle(IntPtr hObject);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool GenerateConsoleCtrlEvent(uint dwCtrlEvent, uint dwProcessGroupId);

        [STAThread]
        private static int Main(string[] args)
        {
            Dictionary<string, string> opts = ParseArguments(args);
            string appCode;
            string version;
            string entryFile;
            if (!opts.TryGetValue("app-code", out appCode) || !AppCodeRegex.IsMatch(appCode))
            {
                WriteLog("rejected_app_code", appCode ?? string.Empty);
                return 2;
            }
            if (!opts.TryGetValue("version", out version) || !SemverRegex.IsMatch(version))
            {
                WriteLog("rejected_version", version ?? string.Empty);
                return 2;
            }
            if (!opts.TryGetValue("entry", out entryFile) || string.IsNullOrEmpty(entryFile))
            {
                WriteLog("rejected_entry", string.Empty);
                return 2;
            }

            string normalizedEntry = entryFile.Replace('/', '\\').TrimStart('\\');
            if (normalizedEntry.Contains("..") || Path.IsPathRooted(normalizedEntry) || !normalizedEntry.EndsWith(".exe", StringComparison.OrdinalIgnoreCase))
            {
                WriteLog("rejected_entry_traversal", normalizedEntry);
                return 2;
            }

            string appsRoot = Path.GetFullPath(DefaultAppsRoot);
            string versionRoot = Path.GetFullPath(Path.Combine(appsRoot, appCode, "v" + version));
            string targetExe = Path.GetFullPath(Path.Combine(versionRoot, normalizedEntry));
            if (!targetExe.StartsWith(appsRoot + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
            {
                WriteLog("rejected_path_escape", targetExe);
                return 3;
            }
            if (!File.Exists(targetExe))
            {
                WriteLog("exe_not_found", targetExe);
                return 4;
            }

            string expectedSha;
            if (opts.TryGetValue("sha256", out expectedSha) && !string.IsNullOrEmpty(expectedSha))
            {
                string actualSha = ComputeSha256(targetExe);
                if (!string.Equals(actualSha, expectedSha, StringComparison.OrdinalIgnoreCase))
                {
                    WriteLog("sha256_mismatch", "expected=" + expectedSha + " actual=" + actualSha);
                    return 5;
                }
            }

            string safeArgs = string.Empty;
            if (opts.TryGetValue("args", out safeArgs) && !string.IsNullOrEmpty(safeArgs))
            {
                if (ForbiddenArgsRegex.IsMatch(safeArgs))
                {
                    WriteLog("rejected_args", safeArgs);
                    return 2;
                }
            }

            string taskId;
            if (!opts.TryGetValue("task-id", out taskId) || string.IsNullOrEmpty(taskId))
            {
                taskId = "win_" + Guid.NewGuid().ToString("N").Substring(0, 12);
            }

            string sessionTemp = Path.Combine(DefaultStateRoot, "tmp", taskId);
            string localOutput = Path.Combine(DefaultStateRoot, "output", taskId);
            string cancelFlag = Path.Combine(DefaultStateRoot, "cancel", taskId + ".flag");
            string statusFile = Path.Combine(localOutput, "status.json");
            string workspaceDir = Directory.Exists(@"U:\") ? @"U:\" : @"C:\Users\Public\Documents";

            Directory.CreateDirectory(sessionTemp);
            Directory.CreateDirectory(localOutput);
            Directory.CreateDirectory(Path.Combine(DefaultStateRoot, "cancel"));

            string remoteOutputRoot = Path.Combine(workspaceDir, "Output", taskId);
            string expandedArgs = (safeArgs ?? string.Empty)
                .Replace("{workspace_dir}", workspaceDir)
                .Replace("{output_dir}", localOutput)
                .Replace("{task_id}", taskId);

            IntPtr jobHandle = CreateKillOnCloseJob();
            try
            {
                ProcessStartInfo startInfo = new ProcessStartInfo
                {
                    FileName = targetExe,
                    Arguments = expandedArgs,
                    WorkingDirectory = Path.GetDirectoryName(targetExe) ?? versionRoot,
                    UseShellExecute = false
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
                Process child = Process.Start(startInfo);
                if (child == null)
                {
                    throw new InvalidOperationException("Target process failed to start.");
                }

                if (jobHandle != IntPtr.Zero)
                {
                    AssignProcessToJobObject(jobHandle, child.Handle);
                }

                bool cancelSent = false;
                DateTime cancelSentAt = DateTime.MinValue;
                while (!child.HasExited)
                {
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
                    Thread.Sleep(500);
                }

                child.WaitForExit(3000);
                CopyOutputsToUserSpace(localOutput, remoteOutputRoot);
                int exitCode = child.HasExited ? child.ExitCode : 137;
                WriteLog("exit", "task=" + taskId + " code=" + exitCode);
                return exitCode;
            }
            catch (Exception ex)
            {
                WriteLog("failed", ex.GetType().Name + ": " + ex.Message);
                return 1;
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

        private static Dictionary<string, string> ParseArguments(string[] args)
        {
            Dictionary<string, string> result = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            for (int i = 0; i < args.Length; i++)
            {
                string current = args[i];
                if (current.StartsWith("--") && i + 1 < args.Length)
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
                byte[] hash = sha.ComputeHash(stream);
                StringBuilder sb = new StringBuilder(hash.Length * 2);
                for (int i = 0; i < hash.Length; i++)
                {
                    sb.Append(hash[i].ToString("x2"));
                }
                return sb.ToString();
            }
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
                Directory.CreateDirectory(DefaultStateRoot);
                string line = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + " [" + eventName + "] " + detail + Environment.NewLine;
                File.AppendAllText(Path.Combine(DefaultStateRoot, "userapp-launcher.log"), line, Encoding.UTF8);
            }
            catch
            {
                // Never crash application startup due to logging failure.
            }
        }
    }
}
