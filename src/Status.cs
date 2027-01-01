using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Net;
using System.Security.Principal;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using Microsoft.Win32;

namespace SpicetifyUpdater
{
    static class Locations
    {
        public static readonly string Local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        public static readonly string Roaming = Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData);
        public static readonly string Spotify = Path.Combine(Roaming, "Spotify");
        public static readonly string Player = Path.Combine(Spotify, "Spotify.exe");
        public static readonly string Bin = Path.Combine(Local, "spicetify");
        public static readonly string Legacy = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "spicetify-cli");
        public static readonly string Data = Path.Combine(Roaming, "spicetify");
        public static readonly string Background = Path.Combine(Local, "SpicetifyUpdater");
        public static readonly bool Admin = new WindowsPrincipal(WindowsIdentity.GetCurrent()).IsInRole(WindowsBuiltInRole.Administrator);
        public static readonly bool Elevated = Admin && !object.Equals(Registry.GetValue(
            @"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System", "EnableLUA", 1), 0);

        public static string FindCli()
        {
            var candidates = new List<string> { Bin, Legacy };
            string processPath = Environment.GetEnvironmentVariable("PATH") ?? "";
            candidates.AddRange(processPath.Split(';'));
            string userPath = Registry.GetValue(@"HKEY_CURRENT_USER\Environment", "Path", "") as string;
            if (!string.IsNullOrEmpty(userPath)) candidates.AddRange(userPath.Split(';'));
            foreach (string folder in candidates)
            {
                string dir = Environment.ExpandEnvironmentVariables(folder.Trim().Trim('"'));
                if (!Regex.IsMatch(dir, @"^[a-zA-Z]:\\")) continue;
                try
                {
                    string file = Path.Combine(dir, "spicetify.exe");
                    if (File.Exists(file)) return file;
                }
                catch (ArgumentException) { }
            }
            return null;
        }
    }

    static class Cli
    {
        internal static string CleanOutput(string text)
        {
            string s = Regex.Replace(text ?? "", @"\x1b\[[0-9;?]*[ -/]*[@-~]", "");
            s = Regex.Replace(s, @"[^\r\n]*\r(?!\n)", "");
            return Regex.Replace(s, @"(\r?\n){3,}", "\n\n").Trim();
        }

        public static string Run(string exe, string args, Action<string> log = null, bool required = true)
        {
            if (log != null) log("> spicetify " + args);
            var start = new ProcessStartInfo(exe, (Locations.Admin ? "--bypass-admin " : "") + args) {
                UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = Path.GetDirectoryName(exe),
                RedirectStandardError = true, RedirectStandardOutput = true, RedirectStandardInput = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
            };
            using (var process = Process.Start(start))
            {
                process.StandardInput.Close();
                var stdout = process.StandardOutput.ReadToEndAsync();
                var stderr = process.StandardError.ReadToEndAsync();
                if (!process.WaitForExit(log == null ? 15000 : 180000))
                {
                    try { process.Kill(); }
                    catch (InvalidOperationException) { }
                    catch (System.ComponentModel.Win32Exception) { }
                    if (required) throw new TimeoutException("Timed out running spicetify " + args);
                    return null;
                }
                Task.WhenAll(stdout, stderr).Wait(5000);
                string outText = stdout.IsCompleted ? stdout.Result : "";
                string errText = stderr.IsCompleted ? stderr.Result : "";
                string output = CleanOutput(outText + "\n" + errText);
                if (log != null && output.Length != 0) log(output);
                if (process.ExitCode == 0) return output;
                if (required) throw new InvalidOperationException("spicetify " + args + " failed.\n" + output);
                return null;
            }
        }

        public static string UserData(string exe)
        {
            string result = Run(exe, "path userdata", required: false) ?? "";
            foreach (string line in result.Split('\n'))
            {
                string path = line.Trim();
                if (Regex.IsMatch(path, @"^[a-zA-Z]:\\") && Directory.Exists(path))
                    return Path.GetFullPath(path);
            }
            return Locations.Data;
        }
    }

    static class Releases
    {
        public static string VersionOf(string text)
        {
            Match m = Regex.Match(text ?? "", @"\d+\.\d+\.\d+(?:-[\w.]+)?");
            return m.Success ? m.Value : null;
        }

        static int ComparePrerelease(string left, string right)
        {
            string[] a = left.Split('.'), b = right.Split('.');
            int len = Math.Min(a.Length, b.Length);
            for (int i = 0; i < len; ++i)
            {
                int na, nb;
                int cmp = int.TryParse(a[i], out na) && int.TryParse(b[i], out nb)
                    ? na.CompareTo(nb)
                    : string.Compare(a[i], b[i], StringComparison.OrdinalIgnoreCase);
                if (cmp != 0) return cmp;
            }
            return a.Length.CompareTo(b.Length);
        }

        public static bool Newer(string latest, string installed)
        {
            if (latest == null || installed == null) return false;
            int li = latest.IndexOf('-'), ri = installed.IndexOf('-');
            Version left, right;
            if (!Version.TryParse(li >= 0 ? latest.Substring(0, li) : latest, out left) ||
                !Version.TryParse(ri >= 0 ? installed.Substring(0, ri) : installed, out right))
                return false;
            if (left != right) return left > right;
            if (li < 0 && ri >= 0) return true;
            if (li >= 0 && ri >= 0) return ComparePrerelease(latest.Substring(li + 1), installed.Substring(ri + 1)) > 0;
            return false;
        }

        public static HttpWebResponse Open(string url, bool probe = false)
        {
            try { ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12 | (SecurityProtocolType)12288; }
            catch (NotSupportedException) { ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12; }
            var request = (HttpWebRequest)WebRequest.Create(url);
            request.UserAgent = "SpicetifyUpdater/" + Program.AppVersion;
            request.Timeout = request.ReadWriteTimeout = probe ? 8000 : 25000;
            request.AllowAutoRedirect = !probe;
            if (probe) request.Method = "HEAD";
            return (HttpWebResponse)request.GetResponse();
        }

        public static string Latest(string project)
        {
            string relative = "spicetify/" + project + "/releases/latest";
            try
            {
                using (var response = Open("https://github.com/" + relative, true))
                {
                    string location = response.Headers["Location"] ?? "";
                    int tagIndex = location.IndexOf("/tag/", StringComparison.OrdinalIgnoreCase);
                    if (tagIndex >= 0)
                    {
                        string version = VersionOf(location.Substring(tagIndex + 5));
                        if (version != null) return version;
                    }
                }
            }
            catch (WebException ex) { if (ex.Response != null) ex.Response.Dispose(); }
            catch (IOException) { }
            try
            {
                using (var response = Open("https://api.github.com/repos/" + relative))
                using (var reader = new StreamReader(response.GetResponseStream()))
                    return VersionOf(Regex.Match(reader.ReadToEnd(), @"""tag_name""\s*:\s*""([^""]+)""").Groups[1].Value);
            }
            catch (WebException ex) { if (ex.Response != null) ex.Response.Dispose(); }
            catch (IOException) { }
            return null;
        }
    }

    // Public fields preserve the --status JSON contract. Local paths stay private.
    public sealed class Status
    {
        public string state, cli_version, latest_cli_version, marketplace_version, latest_marketplace_version;
        public string spotify_version, network_error;
        public bool is_installed, applied_to_spotify, spotify_updated, cli_installed, marketplace_installed;
        public bool marketplace_registered, spotify_desktop, spotify_store, spotify_prefs, is_admin, uac_elevated;
        public bool background_updater_installed, background_updater_running;
        public bool background_updater_startup_disabled, background_updater_outdated;
        internal string Exe, Data;
        internal bool BackgroundEntryPresent, BackupOutdated;
        internal bool Ready { get { return spotify_desktop && spotify_prefs; } }

        internal static string ReadText(string path)
        {
            using (var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            using (var reader = new StreamReader(stream))
                return reader.ReadToEnd();
        }

        internal static string Setting(string file, string section, string key)
        {
            if (!File.Exists(file)) return null;
            string text;
            try { text = ReadText(file); }
            catch (IOException) { return null; }
            catch (UnauthorizedAccessException) { return null; }
            bool inside = false;
            foreach (string raw in text.Split(new[] { "\r\n", "\n" }, StringSplitOptions.None))
            {
                string line = raw.Trim();
                if (line.Length == 0 || line[0] == ';' || line[0] == '#') continue;
                if (line.StartsWith("[")) inside = line.Equals("[" + section + "]", StringComparison.OrdinalIgnoreCase);
                int split = line.IndexOf('=');
                if (inside && split > 0 && line.Substring(0, split).Trim().Equals(key, StringComparison.OrdinalIgnoreCase))
                    return line.Substring(split + 1).Trim();
            }
            return null;
        }

        internal static bool Patched(string folder)
        {
            string ui = Path.Combine(folder, @"Apps\xpui");
            string index = Path.Combine(ui, "index.html");
            if (File.Exists(ui + ".spa") || !File.Exists(index) ||
                !File.Exists(Path.Combine(ui, @"helper\spicetifyWrapper.js")) ||
                !File.Exists(Path.Combine(ui, @"extensions\marketplace\extension.js")) ||
                !File.Exists(Path.Combine(ui, "spicetify-routes-marketplace.js")) ||
                File.GetLastWriteTimeUtc(Path.Combine(folder, "Spotify.exe")) > File.GetLastWriteTimeUtc(index).AddMinutes(1))
                return false;
            try
            {
                string html = ReadText(index);
                return html.Contains("marketplace") && (html.Contains("spicetifyWrapper.js") || html.Contains("Spicetify.Config"));
            }
            catch (IOException) { return false; }
            catch (UnauthorizedAccessException) { return false; }
        }

        internal void Classify()
        {
            cli_installed = cli_version != null;
            is_installed = cli_installed && marketplace_installed && marketplace_registered;
            if (!is_installed) state = cli_installed || marketplace_installed ? "incomplete" : "not_installed";
            else if (Releases.Newer(latest_cli_version, cli_version) ||
                     Releases.Newer(latest_marketplace_version, marketplace_version)) state = "update_available";
            else state = Ready && !applied_to_spotify ? "not_applied" : "up_to_date";
        }

        internal static Status Local()
        {
            var s = new Status {
                spotify_desktop = File.Exists(Locations.Player),
                spotify_prefs = File.Exists(Path.Combine(Locations.Spotify, "prefs")),
                is_admin = Locations.Admin, uac_elevated = Locations.Elevated,
                background_updater_installed = Watcher.Installed,
                background_updater_running = Watcher.Running,
                background_updater_startup_disabled = Watcher.StartupDisabled,
                background_updater_outdated = Watcher.Outdated,
                BackgroundEntryPresent = Watcher.RunEntryPresent,
                Exe = Locations.FindCli(), Data = Locations.Data
            };
            try { s.spotify_store = SpotifySetup.StoreInstalled(); }
            catch (System.ComponentModel.Win32Exception) { /* Setup retries the check before launching. */ }
            if (s.spotify_desktop)
            {
                var v = FileVersionInfo.GetVersionInfo(Locations.Player);
                s.spotify_version = string.Format("{0}.{1}.{2}.{3}", v.FileMajorPart, v.FileMinorPart, v.FileBuildPart, v.FilePrivatePart);
            }
            if (s.Exe != null && !s.uac_elevated)
            {
                s.cli_version = Releases.VersionOf(Cli.Run(s.Exe, "-v", required: false));
                if (s.cli_version != null) s.Data = Cli.UserData(s.Exe);
            }
            string market = Path.Combine(s.Data, @"CustomApps\marketplace");
            s.marketplace_installed = File.Exists(Path.Combine(market, "manifest.json")) || File.Exists(Path.Combine(market, "index.js"));
            string stamp = Path.Combine(market, ".marketplace-version");
            if (s.marketplace_installed && File.Exists(stamp))
            {
                try { s.marketplace_version = Releases.VersionOf(ReadText(stamp)); }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
            string config = Path.Combine(s.Data, "config-xpui.ini");
            string apps = Setting(config, "AdditionalOptions", "custom_apps");
            if (apps == null && s.cli_version != null) apps = Cli.Run(s.Exe, "config custom_apps", required: false);
            s.marketplace_registered = Regex.Split(apps ?? "", @"[\s|]+").Contains("marketplace", StringComparer.OrdinalIgnoreCase);
            string backup = Regex.Match(Setting(config, "Backup", "version") ?? "", @"^\d+\.\d+\.\d+\.\d+").Value;
            string backupWith = Releases.VersionOf(Setting(config, "Backup", "with"));
            s.BackupOutdated = s.cli_version != null && backupWith != null && !backupWith.Equals(s.cli_version, StringComparison.OrdinalIgnoreCase);
            s.spotify_updated = s.cli_version != null && s.spotify_desktop && backup.Length > 0 && backup != s.spotify_version;
            s.applied_to_spotify = s.spotify_desktop && !s.spotify_updated && Patched(Locations.Spotify);
            s.Classify();
            return s;
        }

        internal Status WithReleases()
        {
            var copy = (Status)MemberwiseClone();
            copy.Fetch();
            return copy;
        }

        internal void Fetch()
        {
            var cli = Task.Run(() => Releases.Latest("cli"));
            latest_marketplace_version = Releases.Latest("marketplace");
            latest_cli_version = cli.GetAwaiter().GetResult();
            network_error = latest_cli_version == null || latest_marketplace_version == null
                ? "Could not check all releases on GitHub. Check your connection and refresh." : null;
            Classify();
        }
    }
}
