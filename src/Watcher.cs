using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Threading;
using Microsoft.Win32;

namespace SpicetifyUpdater
{
    static class Watcher
    {
        const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
        const string Value = "SpicetifyUpdaterBackground";
        const string Instance = @"Local\SpicetifyUpdater_BackgroundWatcher";
        const string Stop = Instance + "_Stop";
        static readonly string Copy = Path.Combine(Locations.Background, "SpicetifyUpdater.exe");
        internal static readonly string LogFile = Path.Combine(Locations.Background, "background.log");

        internal static bool Installed
        {
            get { return Registry.GetValue(@"HKEY_CURRENT_USER\" + RunKey, Value, null) != null; }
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
                finally { gate.ReleaseMutex(); }
            }
        }

        internal static void Enable()
        {
            if (Running) Disable();
            Directory.CreateDirectory(Locations.Background);
            string self = Assembly.GetExecutingAssembly().Location;
            if (!self.Equals(Copy, StringComparison.OrdinalIgnoreCase)) File.Copy(self, Copy, true);
            using (var key = Registry.CurrentUser.CreateSubKey(RunKey))
                key.SetValue(Value, "\"" + Copy + "\" --background");
            using (var process = Process.Start(Copy, "--background"))
            {
                for (int i = 0; i < 50 && !Running && !process.HasExited; ++i) Thread.Sleep(100);
                if (!Running) throw new IOException("Could not start the background updater. See " + LogFile);
            }
        }

        internal static void Disable()
        {
            EventWaitHandle stop;
            if (EventWaitHandle.TryOpenExisting(Stop, out stop))
            {
                using (stop) stop.Set();
            }
            else if (Running)
            {
                // Older builds wrote a PID but did not expose a shutdown event.
                string pidFile = Path.Combine(Locations.Background, "background.pid");
                int pid;
                if (File.Exists(pidFile) && int.TryParse(File.ReadAllText(pidFile), out pid))
                {
                    try
                    {
                        using (var legacy = Process.GetProcessById(pid))
                            if (pid != Process.GetCurrentProcess().Id &&
                                Copy.Equals(legacy.MainModule.FileName, StringComparison.OrdinalIgnoreCase))
                                legacy.Kill();
                    }
                    catch (ArgumentException) { }
                }
            }
            for (int i = 0; i < 60 && Running; ++i) Thread.Sleep(100);
            if (Running) throw new IOException("The watcher is busy. Try again later or close the older updater first.");
            using (var key = Registry.CurrentUser.OpenSubKey(RunKey, true))
                if (key != null) key.DeleteValue(Value, false);
            if (!Copy.Equals(Assembly.GetExecutingAssembly().Location, StringComparison.OrdinalIgnoreCase) && File.Exists(Copy))
                DeleteWhenFree(Copy);
        }

        // Windows refuses to delete an EXE until its process is fully gone, which is
        // slightly after the watcher releases its mutex.
        internal static bool DeleteWhenFree(string file, int attempts = 20)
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

        // Repeating a repair that did not help would restart Spotify every 30 minutes.
        static string unresolved;

        internal static bool ShouldAttempt(Status status)
        {
            return status.state != "not_applied" || Signature(status) != unresolved;
        }

        internal static void Record(Status after)
        {
            unresolved = after.state == "not_applied" ? Signature(after) : null;
        }

        static string Signature(Status s)
        {
            return s.spotify_version + "|" + s.cli_version + "|" + s.marketplace_version;
        }

        internal static void Log(string line)
        {
            try
            {
                Directory.CreateDirectory(Locations.Background);
                if (File.Exists(LogFile) && new FileInfo(LogFile).Length >= 128 * 1024)
                {
                    File.Delete(LogFile + ".old");
                    File.Move(LogFile, LogFile + ".old");
                }
                File.AppendAllText(LogFile, DateTime.Now.ToString("s") + "  " + line + Environment.NewLine);
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }

        static void Check(bool remote)
        {
            var status = Status.Local();
            if (!status.Ready || status.state == "not_installed" || status.uac_elevated) return;
            if (remote) status.Fetch();
            if (!ShouldAttempt(status)) return;
            var installer = new Installer(Log, delegate { });
            if (status.state == "not_applied")
            {
                try { installer.Execute(status, Operation.Reapply, true); }
                catch (Exception ex)
                {
                    Log("Reapply failed. " + ex.Message);
                    installer.Execute(status, Operation.Repair, true);
                }
            }
            else if (status.state == "incomplete" || status.state == "update_available")
                installer.Execute(status, Operation.Install, true);
            else return;
            var after = Status.Local();
            Record(after);
            if (after.state == "not_applied")
                Log("Spicetify is still inactive after the repair. Waiting for a Spotify or Spicetify update before trying again.");
        }

        internal static FileSystemWatcher Listen(string directory, AutoResetEvent changed)
        {
            if (!Directory.Exists(directory)) return null;
            var watcher = new FileSystemWatcher(directory);
            watcher.IncludeSubdirectories = true;
            watcher.NotifyFilter = NotifyFilters.FileName | NotifyFilters.DirectoryName;
            Action signal = () => {
                try { changed.Set(); }
                catch (ObjectDisposedException) { } // A queued notification may arrive during shutdown.
            };
            Action<string> checkPath = name => {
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
                        signal();
                        break;
                }
            };
            watcher.Created += (sender, e) => checkPath(e.Name);
            watcher.Deleted += (sender, e) => checkPath(e.Name);
            watcher.Renamed += (sender, e) => { checkPath(e.OldName); checkPath(e.Name); };
            watcher.Error += delegate { signal(); };
            watcher.EnableRaisingEvents = true;
            return watcher;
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
                    var timer = Stopwatch.StartNew();
                    long nextRemote = 0;
                    var signals = new WaitHandle[] { stop, changed };
                    do
                    {
                        bool remote = timer.ElapsedMilliseconds >= nextRemote;
                        int wait;
                        try
                        {
                            // The enabling window holds the gate until it sees the instance mutex.
                            Exclusive(() => { if (!stop.WaitOne(0)) Check(remote); }, 2000);
                            if (remote) nextRemote = timer.ElapsedMilliseconds + 1800000;
                            wait = (int)Math.Max(0, nextRemote - timer.ElapsedMilliseconds);
                        }
                        catch (Exception ex)
                        {
                            Log(ex.Message);
                            if (once) return 1;
                            if (stop.WaitOne(300000)) return 0;
                            continue;
                        }
                        if (once) return 0;
                        // Listen only between checks. Our own patch writes must not trigger a loop.
                        using (var listener = Listen(Locations.Spotify, changed))
                        {
                            int reason = WaitHandle.WaitAny(signals, listener == null ? Math.Min(wait, 300000) : wait);
                            if (reason == 0) return 0;
                            if (reason == 1 && stop.WaitOne(5000)) return 0;
                            changed.Reset();
                        }
                    } while (!stop.WaitOne(0));
                }
            }
            return 0;
        }
    }
}
