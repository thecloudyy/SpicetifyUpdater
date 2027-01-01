using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Runtime.InteropServices;
using System.Threading;
using Microsoft.Win32;

namespace SpicetifyUpdater
{
    enum Operation { Install, Repair, Reapply, Restore, Uninstall }

    sealed class Installer
    {
        readonly Action<string> log;
        readonly Action<int, string> progress;

        internal Installer(Action<string> log, Action<int, string> progress)
        {
            this.log = log;
            this.progress = progress;
        }

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        static extern IntPtr SendMessageTimeout(IntPtr window, uint msg, IntPtr wParam, string value,
            uint flags, uint timeout, out IntPtr result);

        internal static string EditPath(string current, bool remove)
        {
            var parts = current.Split(';').Where(part => {
                string path = Environment.ExpandEnvironmentVariables(part.Trim().Trim('"')).TrimEnd('\\');
                return !path.Equals(Locations.Legacy, StringComparison.OrdinalIgnoreCase) &&
                       !path.Equals(Locations.Bin, StringComparison.OrdinalIgnoreCase);
            }).ToList();
            if (!remove) parts.Add(Locations.Bin);
            return string.Join(";", parts).Trim(';');
        }

        static void UpdatePath(bool remove)
        {
            using (var key = Registry.CurrentUser.CreateSubKey("Environment"))
            {
                string current = (string)key.GetValue("Path", null, RegistryValueOptions.DoNotExpandEnvironmentNames);
                string updated = EditPath(current ?? "", remove);
                if (updated == (current ?? "")) return;
                key.SetValue("Path", updated, current == null ? RegistryValueKind.ExpandString : key.GetValueKind("Path"));
            }
            IntPtr unused;
            SendMessageTimeout(new IntPtr(0xffff), 0x1a, IntPtr.Zero, "Environment", 2, 1000, out unused);
        }

        static string Architecture()
        {
            string arch = Environment.GetEnvironmentVariable("PROCESSOR_ARCHITEW6432") ??
                          Environment.GetEnvironmentVariable("PROCESSOR_ARCHITECTURE");
            return string.Equals(arch, "ARM64", StringComparison.OrdinalIgnoreCase) ? "arm64"
                : Environment.Is64BitOperatingSystem ? "x64" : "x32";
        }

        internal void Download(string url, string path, string label, int begin, int end)
        {
            log(label);
            progress(begin, label);
            Exception lastError = null;
            for (int attempt = 1; attempt <= 3; ++attempt)
            {
                try
                {
                    using (var response = Releases.Open(url))
                    using (var stream = response.GetResponseStream())
                    using (var output = File.Create(path))
                    {
                        byte[] buffer = new byte[65536];
                        int count, last = begin;
                        while ((count = stream.Read(buffer, 0, buffer.Length)) != 0)
                        {
                            output.Write(buffer, 0, count);
                            if (response.ContentLength <= 0) continue;
                            int step = begin + (int)((end - begin) * output.Position / response.ContentLength);
                            step = Math.Min(end, Math.Max(begin, step));
                            if (step > last) progress(last = step, label);
                        }
                        if (output.Length == 0 || (response.ContentLength >= 0 && output.Length != response.ContentLength))
                            throw new IOException("Incomplete download. Please try again.");
                    }
                    return;
                }
                catch (WebException ex)
                {
                    if (ex.Response != null) ex.Response.Dispose();
                    lastError = ex;
                }
                catch (IOException ex) { lastError = ex; }
                if (attempt < 3) Thread.Sleep(1500);
            }
            throw lastError;
        }

        internal static string Extract(string archive, string target, bool cli)
        {
            ZipFile.ExtractToDirectory(archive, target);
            string nested = Path.Combine(target, "marketplace-dist");
            if (!cli && Directory.Exists(nested)) target = nested;
            string[] required = cli ? new[] { "spicetify.exe" } : new[] { "manifest.json", "index.js", "extension.js" };
            if (required.Any(name => !File.Exists(Path.Combine(target, name))))
                throw new InvalidDataException("Missing files in " + Path.GetFileName(archive));
            return target;
        }

        static void CopyFileWithRetry(string source, string destination, bool overwrite)
        {
            for (int attempt = 1; ; ++attempt)
            {
                try { File.Copy(source, destination, overwrite); return; }
                catch (IOException) { if (attempt >= 10) throw; }
                catch (UnauthorizedAccessException) { if (attempt >= 10) throw; }
                Thread.Sleep(100);
            }
        }

        static void TryDeleteDirectory(string path, int attempts = 15)
        {
            if (!Directory.Exists(path)) return;
            for (int i = 0; i < attempts; ++i)
            {
                try { Directory.Delete(path, true); return; }
                catch (DirectoryNotFoundException) { return; }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
                Thread.Sleep(100);
            }
        }

        static void CopyTree(string source, string destination, bool overwrite)
        {
            if ((File.GetAttributes(source) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("Cannot migrate a linked directory. " + source);
            Directory.CreateDirectory(destination);
            foreach (string file in Directory.GetFiles(source))
            {
                string target = Path.Combine(destination, Path.GetFileName(file));
                if (overwrite || !File.Exists(target)) CopyFileWithRetry(file, target, overwrite);
            }
            foreach (string folder in Directory.GetDirectories(source))
                CopyTree(folder, Path.Combine(destination, Path.GetFileName(folder)), overwrite);
        }

        internal static void ReplaceMarket(string source, string destination)
        {
            // Stage beside the destination so the rename works across different temp drives.
            string stage = destination + "." + Guid.NewGuid().ToString("N");
            string previous = stage + ".old";
            try
            {
                CopyTree(source, stage, true);
                if (Directory.Exists(destination)) Directory.Move(destination, previous);
                try { Directory.Move(stage, destination); }
                catch
                {
                    if (Directory.Exists(previous)) Directory.Move(previous, destination);
                    throw;
                }
                TryDeleteDirectory(previous);
            }
            finally { TryDeleteDirectory(stage); }
        }

        internal void Configure(string exe, string market, string theme)
        {
            string data = Cli.UserData(exe);
            string configFile = Path.Combine(data, "config-xpui.ini");
            if (!File.Exists(configFile))
            {
                Cli.Run(exe, "", log);
                data = Cli.UserData(exe);
                configFile = Path.Combine(data, "config-xpui.ini");
            }
            if (File.Exists(configFile))
            {
                string sp = Status.Setting(configFile, "Setting", "spotify_path");
                if (!string.IsNullOrEmpty(sp) && !Directory.Exists(sp) && Directory.Exists(Locations.Spotify))
                    Cli.Run(exe, "config spotify_path \"" + Locations.Spotify + "\"", log, false);
                string pp = Status.Setting(configFile, "Setting", "prefs_path");
                string defaultPrefs = Path.Combine(Locations.Spotify, "prefs");
                if (!string.IsNullOrEmpty(pp) && !File.Exists(pp) && File.Exists(defaultPrefs))
                    Cli.Run(exe, "config prefs_path \"" + defaultPrefs + "\"", log, false);
            }
            if (market != null)
            {
                ReplaceMarket(market, Path.Combine(data, @"CustomApps\marketplace"));
                string folder = Directory.CreateDirectory(Path.Combine(data, @"Themes\marketplace")).FullName;
                CopyFileWithRetry(theme, Path.Combine(folder, "color.ini"), true);
            }
            Cli.Run(exe, "config custom_apps spicetify-marketplace- -q", log, false);
            Cli.Run(exe, "config custom_apps marketplace", log);
            Cli.Run(exe, "config inject_css 1 replace_colors 1", log);
            string current = Status.Setting(configFile, "Setting", "current_theme")
                             ?? Cli.Run(exe, "config current_theme", log);
            if (current.Length == 0 || current.Equals("SpicetifyDefault", StringComparison.OrdinalIgnoreCase))
                Cli.Run(exe, "config current_theme marketplace", log);
        }

        void Install(Status status, bool repair, bool close, string temp)
        {
            if (status.latest_cli_version == null || status.latest_marketplace_version == null) status.Fetch();
            if (status.network_error != null) throw new IOException(status.network_error);
            string cli = null, market = null, theme = Path.Combine(temp, "color.ini");
            string cliVersion = status.latest_cli_version, mpVersion = status.latest_marketplace_version;
            if (repair || !status.cli_installed || Releases.Newer(cliVersion, status.cli_version))
            {
                string archive = Path.Combine(temp, "cli.zip");
                Download("https://github.com/spicetify/cli/releases/download/v" + cliVersion +
                    "/spicetify-" + cliVersion + "-windows-" + Architecture() + ".zip", archive,
                    "Downloading CLI v" + cliVersion, 5, 40);
                cli = Extract(archive, Path.Combine(temp, "cli"), true);
            }
            if (repair || !status.marketplace_installed || status.marketplace_version == null ||
                Releases.Newer(mpVersion, status.marketplace_version))
            {
                string archive = Path.Combine(temp, "marketplace.zip");
                Download("https://github.com/spicetify/marketplace/releases/download/v" + mpVersion +
                    "/marketplace.zip", archive, "Downloading Marketplace v" + mpVersion, 42, 62);
                market = Extract(archive, Path.Combine(temp, "market"), false);
                File.WriteAllText(Path.Combine(market, ".marketplace-version"), mpVersion);
                Download("https://raw.githubusercontent.com/spicetify/marketplace/main/resources/color.ini",
                    theme, "Downloading Marketplace theme", 63, 68);
            }
            WithPlayer(close, () => {
                string exe = status.Exe;
                progress(70, "Configuring Spicetify");
                if (cli != null)
                {
                    if (Directory.Exists(Locations.Legacy))
                    {
                        CopyTree(Locations.Legacy, Locations.Bin, false);
                        log("Migrated legacy files. Originals kept in " + Locations.Legacy);
                    }
                    CopyTree(cli, Locations.Bin, true);
                    UpdatePath(false);
                    exe = Path.Combine(Locations.Bin, "spicetify.exe");
                }
                Configure(exe, market, theme);
                bool refreshBackup = repair || (cli != null && status.cli_installed) || status.BackupOutdated;
                Apply(exe, refreshBackup);
            });
        }

        internal void Apply(string exe, bool refreshBackup)
        {
            // The CLI restarts a running player by itself unless told not to. Closing and
            // reopening Spotify is this app's job, and optional.
            if (refreshBackup) Cli.Run(exe, "-n restore", log, false);
            progress(88, "Applying Spicetify");
            if (Cli.Run(exe, "-n backup apply", log, false) == null) Cli.Run(exe, "-n apply", log);
        }

        static bool WaitForPlayerExit(int timeoutMs)
        {
            var sw = Stopwatch.StartNew();
            while (sw.ElapsedMilliseconds < timeoutMs)
            {
                var remaining = Native.FindByPath(Locations.Player);
                int count = remaining.Count;
                foreach (var p in remaining) p.Dispose();
                if (count == 0) return true;
                Thread.Sleep(100);
            }
            var final = Native.FindByPath(Locations.Player);
            int left = final.Count;
            foreach (var p in final) p.Dispose();
            return left == 0;
        }

        void WithPlayer(bool close, Action action)
        {
            bool reopen = false;
            try
            {
                if (close)
                {
                    var processes = Native.FindByPath(Locations.Player);
                    if (processes.Count > 0)
                    {
                        reopen = true;
                        // Ask main windows to close first so Chromium shuts down helper processes cleanly.
                        foreach (var p in processes)
                        using (p)
                        {
                            try { if (p.MainWindowHandle != IntPtr.Zero) p.CloseMainWindow(); }
                            catch (InvalidOperationException) { }
                            catch (System.ComponentModel.Win32Exception) { }
                        }
                        if (!WaitForPlayerExit(3000))
                        {
                            foreach (var p in Native.FindByPath(Locations.Player))
                            using (p)
                            {
                                try { p.Kill(); }
                                catch (InvalidOperationException) { }
                                catch (System.ComponentModel.Win32Exception) { }
                            }
                            if (!WaitForPlayerExit(5000))
                                throw new IOException("Close Spotify, then try again.");
                        }
                    }
                }
                action();
            }
            finally
            {
                if (reopen && File.Exists(Locations.Player))
                {
                    try
                    {
                        using (Process.Start(new ProcessStartInfo(Locations.Player) {
                            UseShellExecute = true, WorkingDirectory = Locations.Spotify
                        })) { }
                    }
                    catch (Exception ex) { log("Could not reopen Spotify. " + ex.Message); }
                }
            }
        }

        void Remove(Status status)
        {
            // Never recursively delete a path returned by an external CLI.
            foreach (string dir in new[] { Locations.Bin, Locations.Data, Locations.Legacy })
            {
                if (!Directory.Exists(dir)) continue;
                if ((File.GetAttributes(dir) & FileAttributes.ReparsePoint) != 0)
                    throw new IOException("Linked folder left untouched. " + dir);
                log("Removing " + dir);
                TryDeleteDirectory(dir, 20);
                if (Directory.Exists(dir)) Directory.Delete(dir, true);
            }
            UpdatePath(true);
            if (!status.Data.Equals(Locations.Data, StringComparison.OrdinalIgnoreCase))
                log("Custom user data left in " + status.Data);
        }

        internal void Execute(Status status, Operation op, bool close)
        {
            if (status.uac_elevated) throw new InvalidOperationException("Start the updater without administrator privileges.");
            if (op != Operation.Uninstall && op != Operation.Restore && !status.Ready)
                throw new InvalidOperationException("Install desktop Spotify and open it once first.");
            if (op == Operation.Install || op == Operation.Repair)
            {
                string temp = Directory.CreateDirectory(Path.Combine(Path.GetTempPath(), "Spicetify-" + Guid.NewGuid().ToString("N"))).FullName;
                try { Install(status, op == Operation.Repair, close, temp); }
                finally { TryDeleteDirectory(temp); }
            }
            else
            {
                if (op == Operation.Uninstall) Watcher.Disable();
                WithPlayer(close, () => {
                    if (op == Operation.Reapply)
                    {
                        progress(50, "Applying Spicetify");
                        if (status.spotify_updated)
                        {
                            if (Cli.Run(status.Exe, "-n backup apply", log, false) == null) Cli.Run(status.Exe, "-n apply", log);
                        }
                        else if (status.BackupOutdated)
                            Apply(status.Exe, true);
                        else if (Cli.Run(status.Exe, "-n apply", log, false) == null)
                            Cli.Run(status.Exe, "-n backup apply", log);
                        return;
                    }
                    progress(45, "Restoring Spotify");
                    if (op == Operation.Restore || (status.cli_installed && status.spotify_desktop))
                        Cli.Run(status.Exe, "-n restore", log, op == Operation.Restore || !File.Exists(Path.Combine(Locations.Spotify, @"Apps\xpui.spa")));
                    if (op == Operation.Uninstall) Remove(status);
                });
            }
            progress(100, "Done");
            log(op + " completed.");
        }
    }
}
