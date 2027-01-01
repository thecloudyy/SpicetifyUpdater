using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using Microsoft.Win32;

namespace SpicetifyUpdater
{
    static class Native
    {
        const uint ProcessQueryLimitedInformation = 0x1000;

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern IntPtr OpenProcess(uint access, bool inherit, int pid);

        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        static extern bool QueryFullProcessImageName(IntPtr process, int flags, StringBuilder buffer, ref int size);

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool CloseHandle(IntPtr handle);

        internal static string ProcessPath(int pid)
        {
            IntPtr handle = OpenProcess(ProcessQueryLimitedInformation, false, pid);
            if (handle == IntPtr.Zero) return null;
            try
            {
                var buffer = new StringBuilder(1024);
                int size = buffer.Capacity;
                return QueryFullProcessImageName(handle, 0, buffer, ref size) ? buffer.ToString(0, size) : null;
            }
            finally { CloseHandle(handle); }
        }

        internal static List<Process> FindByPath(string executablePath, int excludePid = -1)
        {
            var result = new List<Process>();
            string name = Path.GetFileNameWithoutExtension(executablePath);
            foreach (var p in Process.GetProcessesByName(name))
            {
                bool keep = false;
                try
                {
                    if (p.Id != excludePid)
                    {
                        string path = ProcessPath(p.Id);
                        if (path != null && executablePath.Equals(path, StringComparison.OrdinalIgnoreCase))
                            keep = true;
                    }
                }
                catch (InvalidOperationException) { }
                catch (System.ComponentModel.Win32Exception) { }
                if (keep) result.Add(p);
                else p.Dispose();
            }
            return result;
        }
    }

    enum ExclusiveResult { Ran, Busy, Stopped }

    static class Watcher
    {
        const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
        const string ApprovedKey = @"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run";
        const string Value = "SpicetifyUpdaterBackground";
        const string Instance = @"Local\SpicetifyUpdater_BackgroundWatcher";
        const string Stop = Instance + "_Stop";
        static readonly string Copy = Path.Combine(Locations.Background, "SpicetifyUpdater.exe");
        internal static readonly string LogFile = Path.Combine(Locations.Background, "background.log");

        internal static bool IsStartupDisabled(byte[] data)
        {
            return data != null && data.Length > 0 && (data[0] & 1) != 0;
        }

        internal static bool StartupDisabled
        {
            get { return IsStartupDisabled(Registry.GetValue(@"HKEY_CURRENT_USER\" + ApprovedKey, Value, null) as byte[]); }
        }

        internal static bool RunEntryPresent
        {
            get { return Registry.GetValue(@"HKEY_CURRENT_USER\" + RunKey, Value, null) != null; }
        }

        internal static bool Installed
        {
            get
            {
                string command = Registry.GetValue(@"HKEY_CURRENT_USER\" + RunKey, Value, null) as string;
                if (string.IsNullOrEmpty(command)) return false;
                string expected = "\"" + Copy + "\" --background";
                return command.Trim().Equals(expected, StringComparison.OrdinalIgnoreCase) &&
                       File.Exists(Copy) && !StartupDisabled;
            }
        }

        internal static bool Running
        {
            get
            {
                Mutex existing;
                if (!Mutex.TryOpenExisting(Instance, out existing)) return false;
                existing.Dispose();
                return true;
            }
        }

        internal static bool Outdated
        {
            get
            {
                if (!Running && !RunEntryPresent) return false;
                string self = Assembly.GetExecutingAssembly().Location;
                if (self.Equals(Copy, StringComparison.OrdinalIgnoreCase)) return false;
                if (!File.Exists(Copy)) return true;
                return !FilesEqual(self, Copy);
            }
        }

        internal static bool FilesEqual(string a, string b)
        {
            try
            {
                using (var fa = File.Open(a, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                using (var fb = File.Open(b, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                {
                    if (fa.Length != fb.Length) return false;
                    byte[] ba = new byte[16384], bb = new byte[16384];
                    int ra;
                    while ((ra = fa.Read(ba, 0, ba.Length)) > 0)
                    {
                        int offset = 0;
                        while (offset < ra)
                        {
                            int rb = fb.Read(bb, offset, ra - offset);
                            if (rb == 0) return false;
                            offset += rb;
                        }
                        for (int i = 0; i < ra; ++i)
                            if (ba[i] != bb[i]) return false;
                    }
                    return true;
                }
            }
            catch (IOException) { return false; }
            catch (UnauthorizedAccessException) { return false; }
        }

        internal static void RequestStop()
        {
            EventWaitHandle stop;
            if (EventWaitHandle.TryOpenExisting(Stop, out stop))
                using (stop) stop.Set();
        }

        internal static void Exclusive(Action action, int timeout = 0)
        {
            using (var gate = new Mutex(false, Instance + "_Work"))
            {
                try
                {
                    if (!gate.WaitOne(timeout)) throw new InvalidOperationException("Another update is running. Try again shortly.");
                }
                catch (AbandonedMutexException) { }
                try { action(); }
                finally
                {
                    try { gate.ReleaseMutex(); }
                    catch (ApplicationException) { }
                }
            }
        }

        internal static ExclusiveResult TryExclusive(WaitHandle stop, Action action, int timeout)
        {
            using (var gate = new Mutex(false, Instance + "_Work"))
            {
                int acquired;
                try { acquired = WaitHandle.WaitAny(new WaitHandle[] { stop, gate }, timeout); }
                catch (AbandonedMutexException) { acquired = 1; }
                if (acquired == 0) return ExclusiveResult.Stopped;
                if (acquired == WaitHandle.WaitTimeout) return ExclusiveResult.Busy;
                try { action(); return ExclusiveResult.Ran; }
                finally
                {
                    try { gate.ReleaseMutex(); }
                    catch (ApplicationException) { }
                }
            }
        }

        static bool OtherCopyRunning()
        {
            var others = Native.FindByPath(Copy, Process.GetCurrentProcess().Id);
            bool any = others.Count > 0;
            foreach (var p in others) p.Dispose();
            return any;
        }

        static void StopRunning()
        {
            bool signaled = false;
            EventWaitHandle stop;
            if (EventWaitHandle.TryOpenExisting(Stop, out stop))
            {
                using (stop) stop.Set();
                signaled = true;
            }
            if (!signaled && (Running || OtherCopyRunning()))
            {
                // Older builds wrote a PID or ran without a shutdown event.
                string pidFile = Path.Combine(Locations.Background, "background.pid");
                int pid;
                if (File.Exists(pidFile) && int.TryParse(File.ReadAllText(pidFile), out pid))
                {
                    try
                    {
                        using (var legacy = Process.GetProcessById(pid))
                        {
                            string path = Native.ProcessPath(pid);
                            if (pid != Process.GetCurrentProcess().Id &&
                                Copy.Equals(path, StringComparison.OrdinalIgnoreCase))
                                legacy.Kill();
                        }
                    }
                    catch (ArgumentException) { }
                    catch (InvalidOperationException) { }
                    catch (System.ComponentModel.Win32Exception) { }
                }
                foreach (var p in Native.FindByPath(Copy, Process.GetCurrentProcess().Id))
                using (p)
                {
                    try { p.Kill(); }
                    catch (InvalidOperationException) { }
                    catch (System.ComponentModel.Win32Exception) { }
                }
            }
            for (int i = 0; i < 100 && Running; ++i) Thread.Sleep(100);
            if (Running) throw new IOException("The background updater is busy finishing an update. Try again shortly.");
            // Wait briefly for the exited watcher process to release its EXE handle.
            for (int i = 0; i < 30 && OtherCopyRunning(); ++i) Thread.Sleep(100);
        }

        internal static bool CopyWhenFree(string source, string destination, int attempts = 30)
        {
            for (; attempts > 0; --attempts)
            {
                try { File.Copy(source, destination, true); return true; }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
                Thread.Sleep(100);
            }
            return false;
        }

        static void ClearStartupApproval()
        {
            using (var approved = Registry.CurrentUser.OpenSubKey(ApprovedKey, true))
                if (approved != null) approved.DeleteValue(Value, false);
        }

        internal static void Enable()
        {
            if (Running || OtherCopyRunning()) StopRunning();
            Directory.CreateDirectory(Locations.Background);
            string self = Assembly.GetExecutingAssembly().Location;
            if (!self.Equals(Copy, StringComparison.OrdinalIgnoreCase) && !CopyWhenFree(self, Copy))
                throw new IOException("Could not update " + Copy + ". Close any running updater and try again.");
            using (var key = Registry.CurrentUser.CreateSubKey(RunKey))
                key.SetValue(Value, "\"" + Copy + "\" --background");
            ClearStartupApproval();
            var info = new ProcessStartInfo(Copy, "--background") {
                UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = Locations.Background
            };
            using (var process = Process.Start(info))
            {
                for (int i = 0; i < 60 && !Running && !process.HasExited; ++i) Thread.Sleep(100);
                if (!Running) throw new IOException("Could not start the background updater. See " + LogFile);
            }
        }

        internal static void Disable()
        {
            StopRunning();
            using (var key = Registry.CurrentUser.OpenSubKey(RunKey, true))
                if (key != null) key.DeleteValue(Value, false);
            ClearStartupApproval();
            string pidFile = Path.Combine(Locations.Background, "background.pid");
            if (File.Exists(pidFile)) DeleteWhenFree(pidFile, 5);
            if (!Copy.Equals(Assembly.GetExecutingAssembly().Location, StringComparison.OrdinalIgnoreCase) && File.Exists(Copy))
                DeleteWhenFree(Copy);
        }

        // Windows refuses to delete an EXE until its process is fully gone, which is
        // slightly after the watcher releases its mutex.
        internal static bool DeleteWhenFree(string file, int attempts = 30)
        {
            for (; attempts > 0; --attempts)
            {
                try { File.Delete(file); return true; }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
                Thread.Sleep(100);
            }
            return false;
        }

        // Repeating an update or repair that did not resolve the state would restart Spotify every 30 minutes.
        static string unresolved;

        internal static bool ShouldAttempt(Status status)
        {
            if (status.state == "up_to_date" || status.state == "not_installed") return true;
            return Signature(status) != unresolved;
        }

        internal static void Record(Status after)
        {
            unresolved = after.state == "up_to_date" || after.state == "not_installed" ? null : Signature(after);
        }

        static string Signature(Status s)
        {
            return s.state + "|" + s.spotify_version + "|" + s.cli_version + "|" + s.marketplace_version + "|" +
                   s.latest_cli_version + "|" + s.latest_marketplace_version;
        }

        internal static void Log(string line)
        {
            try
            {
                Directory.CreateDirectory(Locations.Background);
                if (File.Exists(LogFile) && new FileInfo(LogFile).Length >= 128 * 1024)
                {
                    if (File.Exists(LogFile + ".old")) File.Delete(LogFile + ".old");
                    File.Move(LogFile, LogFile + ".old");
                }
                File.AppendAllText(LogFile, DateTime.Now.ToString("s") + "  " + line + Environment.NewLine);
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }

        static void Check(bool remote, out bool didRemote, out bool hadNetworkError)
        {
            didRemote = false;
            hadNetworkError = false;
            var status = Status.Local();
            if (!status.Ready || status.state == "not_installed" || status.uac_elevated) return;
            if (remote || status.spotify_updated || status.state == "not_applied" || status.state == "incomplete")
            {
                status.Fetch();
                didRemote = true;
                hadNetworkError = status.network_error != null;
            }
            if (!ShouldAttempt(status)) return;
            var installer = new Installer(Log, delegate { });
            if (status.state == "not_applied")
            {
                try { installer.Execute(status, Operation.Reapply, true); }
                catch (Exception ex)
                {
                    Log("Reapply failed. " + ex.Message);
                    if (hadNetworkError) throw;
                    installer.Execute(status, Operation.Repair, true);
                }
            }
            else if (status.state == "incomplete" || status.state == "update_available")
            {
                if (hadNetworkError && (status.latest_cli_version == null || status.latest_marketplace_version == null))
                    return;
                installer.Execute(status, Operation.Install, true);
            }
            else
            {
                Record(status);
                return;
            }
            var after = Status.Local();
            after.latest_cli_version = status.latest_cli_version;
            after.latest_marketplace_version = status.latest_marketplace_version;
            after.Classify();
            Record(after);
            if (after.state != "up_to_date")
                Log("Spicetify is still " + after.state.Replace('_', ' ') +
                    " after the update attempt. Waiting for a Spotify or Spicetify update before trying again.");
        }

        internal static bool IsWatchedPath(string name)
        {
            if (string.IsNullOrEmpty(name)) return false;
            switch (name.ToLowerInvariant())
            {
                case "spotify.exe":
                case "apps":
                case @"apps\xpui":
                case @"apps\xpui.spa":
                case @"apps\xpui\index.html":
                case @"apps\xpui\helper\spicetifywrapper.js":
                case @"apps\xpui\extensions\marketplace\extension.js":
                case @"apps\xpui\spicetify-routes-marketplace.js":
                    return true;
                default:
                    return false;
            }
        }

        internal static FileSystemWatcher Listen(string directory, AutoResetEvent changed)
        {
            if (!Directory.Exists(directory)) return null;
            FileSystemWatcher watcher = null;
            try
            {
                watcher = new FileSystemWatcher(directory) {
                    IncludeSubdirectories = true,
                    InternalBufferSize = 65536,
                    NotifyFilter = NotifyFilters.FileName | NotifyFilters.DirectoryName |
                                   NotifyFilters.LastWrite | NotifyFilters.Size
                };
                Action signal = () => {
                    try { changed.Set(); }
                    catch (ObjectDisposedException) { } // A queued notification may arrive during shutdown.
                };
                Action<string> checkPath = name => { if (IsWatchedPath(name)) signal(); };
                watcher.Created += (sender, e) => checkPath(e.Name);
                watcher.Changed += (sender, e) => checkPath(e.Name);
                watcher.Deleted += (sender, e) => checkPath(e.Name);
                watcher.Renamed += (sender, e) => { checkPath(e.OldName); checkPath(e.Name); };
                watcher.Error += delegate { signal(); };
                watcher.EnableRaisingEvents = true;
                return watcher;
            }
            catch (ArgumentException) { if (watcher != null) watcher.Dispose(); return null; }
            catch (IOException) { if (watcher != null) watcher.Dispose(); return null; }
            catch (UnauthorizedAccessException) { if (watcher != null) watcher.Dispose(); return null; }
        }

        internal static bool Settle(WaitHandle stop, WaitHandle changed, int quietMs = 5000, int maxMs = 60000)
        {
            var signals = new WaitHandle[] { stop, changed };
            var elapsed = Stopwatch.StartNew();
            while (elapsed.ElapsedMilliseconds < maxMs)
            {
                int remaining = (int)Math.Max(1, maxMs - elapsed.ElapsedMilliseconds);
                int reason = WaitHandle.WaitAny(signals, Math.Min(quietMs, remaining));
                if (reason == 0) return false; // stop requested
                if (reason == WaitHandle.WaitTimeout) return true; // quiet period reached
            }
            return !stop.WaitOne(0);
        }

        internal static int Run(bool once)
        {
            bool created;
            using (var instance = new Mutex(false, Instance, out created))
            {
                if (!created) return 0;
                using (var stop = new EventWaitHandle(false, EventResetMode.ManualReset, Stop))
                using (var changed = new AutoResetEvent(false))
                {
                    stop.Reset();
                    if (!once) Log("Background updater started (v" + Program.AppVersion + ").");
                    DateTime nextRemote = DateTime.UtcNow;
                    int networkBackoffSec = 60;
                    int errorBackoffSec = 60;
                    var signals = new WaitHandle[] { stop, changed };
                    bool forceCheck = true;
                    do
                    {
                        bool remote = DateTime.UtcNow >= nextRemote;
                        if (forceCheck || remote)
                        {
                            forceCheck = false;
                            bool didRemote = false, hadNetworkError = false;
                            try
                            {
                                var result = TryExclusive(stop, () => {
                                    if (!stop.WaitOne(0)) Check(remote, out didRemote, out hadNetworkError);
                                }, once ? 5000 : 15000);
                                if (result == ExclusiveResult.Stopped) break;
                                if (result == ExclusiveResult.Busy)
                                {
                                    if (once) throw new InvalidOperationException("Another update is running. Try again shortly.");
                                    forceCheck = true;
                                    if (stop.WaitOne(10000)) break;
                                    continue;
                                }
                                errorBackoffSec = 60;
                                if (hadNetworkError)
                                {
                                    nextRemote = DateTime.UtcNow.AddSeconds(networkBackoffSec);
                                    networkBackoffSec = Math.Min(networkBackoffSec * 2, 1800);
                                }
                                else if (didRemote || remote)
                                {
                                    networkBackoffSec = 60;
                                    nextRemote = DateTime.UtcNow.AddMinutes(30);
                                }
                            }
                            catch (Exception ex)
                            {
                                Log(ex.Message);
                                if (once) return 1;
                                int waitError = errorBackoffSec * 1000;
                                errorBackoffSec = Math.Min(errorBackoffSec * 2, 300);
                                if (stop.WaitOne(waitError)) break;
                                forceCheck = true;
                                continue;
                            }
                        }
                        if (once) return 0;
                        // Listen only between checks. Our own patch writes must not trigger a loop.
                        try
                        {
                            using (var listener = Listen(Locations.Spotify, changed))
                            {
                                while (!stop.WaitOne(0))
                                {
                                    int remaining = (int)Math.Max(1000, Math.Min(300000, (nextRemote - DateTime.UtcNow).TotalMilliseconds));
                                    int reason = WaitHandle.WaitAny(signals, remaining);
                                    if (reason == 0) break;
                                    if (reason == 1)
                                    {
                                        if (!Settle(stop, changed, 5000, 60000)) break;
                                        changed.Reset();
                                        forceCheck = true;
                                        break;
                                    }
                                    if (DateTime.UtcNow >= nextRemote) break;
                                    if (listener == null && Directory.Exists(Locations.Spotify))
                                    {
                                        forceCheck = true;
                                        break;
                                    }
                                }
                            }
                        }
                        catch (Exception ex)
                        {
                            Log("Watcher error: " + ex.Message);
                            if (stop.WaitOne(10000)) break;
                        }
                    } while (!stop.WaitOne(0));
                    if (!once) Log("Background updater stopped.");
                }
            }
            return 0;
        }
    }
}
