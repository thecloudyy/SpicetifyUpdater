using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace SpicetifyUpdater
{
    static class Tests
    {
        static int count;
        static void Check(bool condition, string name)
        {
            if (!condition) throw new Exception("Failed: " + name);
            ++count;
        }

        static void States()
        {
            var s = new Status { spotify_desktop = true, spotify_prefs = true };
            s.Classify();
            Check(s.state == "not_installed", "empty");
            s.cli_version = "2.9.9";
            s.marketplace_installed = true;
            s.Classify();
            Check(s.state == "incomplete", "unregistered");
            s.marketplace_registered = true;
            s.Classify();
            Check(s.state == "not_applied", "patch missing");
            s.applied_to_spotify = true;
            s.Classify();
            Check(s.state == "up_to_date" && s.is_installed, "installed offline");
            s.latest_cli_version = "2.10.0";
            s.Classify();
            Check(s.state == "update_available", "numeric CLI update");
            s.latest_cli_version = null;
            s.marketplace_version = "1.0.2";
            s.latest_marketplace_version = "1.0.12";
            s.Classify();
            Check(s.state == "update_available", "Marketplace only");
            Check(Releases.Newer("1.0.0", "1.0.0-beta.1"), "stable release");
            Check(Releases.Newer("1.0.0-beta.10", "1.0.0-beta.2"), "prerelease numeric order");
            Check(!Releases.Newer("1.0.0-beta.2", "1.0.0-beta.10"), "prerelease no downgrade");
            Check(!Releases.Newer("1.0.2", "1.1.0"), "no downgrade");
            Check(Releases.VersionOf("spicetify v2.46.7") == "2.46.7", "version parsing");
            Check(Cli.CleanOutput("\x1b[32m- Working\r\\ Working\rsuccess Done\n\n\n\nok") == "success Done\n\nok", "clean CLI spinner output");
            var json = new JavaScriptSerializer().Serialize(s);
            Check(json.Contains("\"is_installed\":true") && !json.Contains("Data"), "status schema");
            string path = @"%USERPROFILE%\Tools;" + Locations.Legacy + ";" + Locations.Bin + "\\";
            string updated = Installer.EditPath(path, false);
            Check(updated == @"%USERPROFILE%\Tools;" + Locations.Bin, "PATH migration");
            Check(Installer.EditPath(updated, false) == updated, "PATH idempotence");
            Check(Installer.EditPath(updated, true) == @"%USERPROFILE%\Tools", "PATH removal");
            Check(!Watcher.IsStartupDisabled(null), "startup approval null");
            Check(!Watcher.IsStartupDisabled(new byte[0]), "startup approval empty");
            Check(!Watcher.IsStartupDisabled(new byte[] { 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0 }), "startup enabled 0x02");
            Check(!Watcher.IsStartupDisabled(new byte[] { 6, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0 }), "startup enabled 0x06");
            Check(Watcher.IsStartupDisabled(new byte[] { 3, 0, 0, 0, 3, 23, 128, 120, 40, 154, 221, 1 }), "startup disabled 0x03");
            Check(Watcher.IsStartupDisabled(new byte[] { 7, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0 }), "startup disabled 0x07");
            Check(Application.ExecutablePath.Equals(Native.ProcessPath(Process.GetCurrentProcess().Id), StringComparison.OrdinalIgnoreCase), "native process path");
        }

        static void Fixture(string root, string relative, string text = "")
        {
            string path = Path.Combine(root, relative);
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            File.WriteAllText(path, text);
        }

        static void PatchDetection(string root)
        {
            const string config = "config-xpui.ini";
            Fixture(root, config, "[Setting]\n; current_theme = ignored\ncurrent_theme = night\n# color_scheme = ignored\n[AdditionalOptions]\ncustom_apps = lyrics|marketplace\n[Backup]\nversion = 1.2.3.4\nwith = 2.46.7");
            Check(Status.Setting(Path.Combine(root, config), "Setting", "current_theme") == "night", "theme");
            Check(Status.Setting(Path.Combine(root, config), "Setting", "color_scheme") == null, "comment ignored");
            Check(Status.Setting(Path.Combine(root, config), "backup", "VERSION") == "1.2.3.4", "backup");
            Check(Status.Setting(Path.Combine(root, config), "Backup", "with") == "2.46.7", "backup with");
            Fixture(root, "Spotify.exe");
            Fixture(root, @"Apps\xpui\index.html", "spicetifyWrapper.js marketplace");
            Fixture(root, @"Apps\xpui\helper\spicetifyWrapper.js");
            Fixture(root, @"Apps\xpui\extensions\marketplace\extension.js");
            Check(!Status.Patched(root), "missing route");
            Fixture(root, @"Apps\xpui\spicetify-routes-marketplace.js");
            Check(Status.Patched(root), "active");
            File.SetLastWriteTimeUtc(Path.Combine(root, "Spotify.exe"), DateTime.UtcNow.AddMinutes(2));
            Check(!Status.Patched(root), "new player");
            File.SetLastWriteTimeUtc(Path.Combine(root, "Spotify.exe"), DateTime.UtcNow);
            Fixture(root, @"Apps\xpui.spa");
            Check(!Status.Patched(root), "restored");
        }

        static void Archives(string root)
        {
            string input = Path.Combine(root, "input");
            string zip = Path.Combine(root, "sample.zip");
            Fixture(input, @"marketplace-dist\manifest.json");
            Fixture(input, @"marketplace-dist\index.js");
            Fixture(input, @"marketplace-dist\extension.js", "new");
            ZipFile.CreateFromDirectory(input, zip);
            string extracted = Installer.Extract(zip, Path.Combine(root, "output"), false);
            string dest = Path.Combine(root, "marketplace");
            Fixture(dest, "old.js");
            Installer.ReplaceMarket(extracted, dest);
            Check(!File.Exists(Path.Combine(dest, "old.js")) && File.ReadAllText(Path.Combine(dest, "extension.js")) == "new", "swap");
            try { Installer.Extract(zip, Path.Combine(root, "bad"), true); Check(false, "missing CLI accepted"); }
            catch (InvalidDataException) { Check(true, "rejected invalid package"); }
            using (var z = ZipFile.Open(Path.Combine(root, "escape.zip"), ZipArchiveMode.Create))
                z.CreateEntry("../outside");
            try { Installer.Extract(Path.Combine(root, "escape.zip"), Path.Combine(root, "unsafe"), true); }
            catch (IOException) { }
            Check(!File.Exists(Path.Combine(root, "outside")), "path traversal");
            foreach (string name in new[] { "cli", "marketplace" })
            {
                string archive = Path.Combine("build", name + ".zip");
                if (!File.Exists(archive)) continue;
                Installer.Extract(archive, Path.Combine(root, name + "-real"), name == "cli");
                Console.WriteLine("Validated " + archive);
            }
        }

        static void Interface()
        {
            Application.EnableVisualStyles();
            using (var window = new MainWindow(false))
            {
                window.StartPosition = FormStartPosition.Manual;
                window.Location = new Point(-20000, -20000);
                window.ShowInTaskbar = false;
                window.Show();
                Application.DoEvents();
                var status = new Status { spotify_desktop = true, spotify_prefs = true, spotify_version = "1.2.34.567",
                    cli_version = "2.46.7", marketplace_registered = true, marketplace_installed = true,
                    marketplace_version = "1.0.12", applied_to_spotify = true };
                status.Classify();
                window.Render(status);
                Check(window.Controls.OfType<Button>().Any(b => b.Text == "Reapply to Spotify" && b.Enabled), "primary action");
                using (var bitmap = new Bitmap(window.Width, window.Height))
                {
                    window.DrawToBitmap(bitmap, new Rectangle(Point.Empty, bitmap.Size));
                    bitmap.Save(@"build\preview.png");
                }

                // Background updater attention states
                var allButtons = window.Controls.Cast<Control>().SelectMany(c => c.Controls.Cast<Control>().Concat(new[] { c })).OfType<Button>().ToList();
                status.background_updater_startup_disabled = true;
                status.BackgroundEntryPresent = true;
                window.Render(status);
                Check(allButtons.Any(b => b.Text == "Fix" && b.Visible && b.Enabled), "startup disabled shows Fix");
                Check(allButtons.Any(b => b.Text == "Remove" && b.Visible && b.Enabled), "startup disabled shows Remove");
                using (var bitmap = new Bitmap(window.Width, window.Height))
                {
                    window.DrawToBitmap(bitmap, new Rectangle(Point.Empty, bitmap.Size));
                    bitmap.Save(@"build\bg_fix.png");
                }

                status.background_updater_startup_disabled = false;
                status.background_updater_running = true;
                status.background_updater_installed = true;
                status.background_updater_outdated = true;
                window.Render(status);
                Check(allButtons.Any(b => b.Text == "Update" && b.Visible && b.Enabled), "outdated watcher shows Update");

                status.background_updater_running = false;
                status.background_updater_installed = false;
                status.background_updater_outdated = false;
                status.BackgroundEntryPresent = true;
                window.Render(status);
                Check(allButtons.Any(b => b.Text == "Start" && b.Visible && b.Enabled), "stopped watcher shows Start");

                status.BackgroundEntryPresent = false;
                status.spotify_desktop = false;
                window.Render(status);
                Check(window.Controls.OfType<Button>().Any(b => b.Text == "Install Spotify Desktop" && b.Enabled), "missing player");
                status.spotify_store = true;
                window.Render(status);
                Check(window.Controls.OfType<Button>().Any(b => b.Text == "Switch to Spotify Desktop" && b.Enabled), "Store migration");
                using (var bitmap = new Bitmap(window.Width, window.Height))
                {
                    window.DrawToBitmap(bitmap, new Rectangle(Point.Empty, bitmap.Size));
                    bitmap.Save(@"build\switch.png");
                }
                status.spotify_desktop = true;
                status.spotify_prefs = false;
                window.Render(status);
                Check(window.Controls.OfType<Button>().Any(b => b.Text == "Remove Store edition" && b.Visible), "coexisting editions");
                Check(window.Controls.OfType<Button>().Any(b => b.Text == "Open Spotify" && b.Enabled), "first sign-in");
                status.uac_elevated = true;
                window.Render(status);
                Check(!window.Controls.OfType<Button>().Any(b => b.Text == "Remove Store edition" && b.Visible), "no elevated removal");
            }
        }

        static void SpotifyMigration()
        {
            bool store = true;
            string calls = "";
            Action verify = () => calls += "verify ";
            Action remove = () => { store = false; calls += "remove "; };
            Action launch = () => calls += "launch";
            try { SpotifySetup.Switch(false, verify, () => store, remove, launch); }
            catch (InvalidOperationException) { }
            Check(store && calls == "verify ", "no removal without consent");

            calls = "";
            try { SpotifySetup.Switch(true, () => { throw new IOException(); }, () => store, remove, launch); }
            catch (IOException) { }
            Check(store && calls == "", "verification failure preserves the Store app");
            try { SpotifySetup.Switch(true, verify, () => store, () => { throw new IOException(); }, launch); }
            catch (IOException) { }
            Check(calls == "verify ", "removal error prevents launch");
            calls = "";
            try { SpotifySetup.Switch(true, verify, () => store, delegate { }, launch); }
            catch (InvalidOperationException) { }
            Check(calls == "verify ", "still registered after removal");

            calls = "";
            SpotifySetup.Switch(true, verify, () => store, remove, launch);
            Check(!store && calls == "verify remove launch", "verified Store switch order");
            calls = "";
            SpotifySetup.Switch(false, verify, () => store, remove, launch);
            Check(calls == "verify launch", "direct installation");
            Check(SpotifySetup.Url == "https://download.scdn.co/SpotifySetup.exe", "official installer URL");

            bool rejected = false;
            try { SpotifySetup.Verify(Application.ExecutablePath); }
            catch (InvalidOperationException) { rejected = true; }
            Check(rejected, "reject unsigned executable");
            string file = Path.GetFullPath(@"build\SpotifySetup.exe");
            if (File.Exists(file))
            {
                using (File.Open(file, FileMode.Open, FileAccess.Read, FileShare.Read)) SpotifySetup.Verify(file);
                Console.WriteLine("Verified Spotify AB signature on the official installer.");
            }
        }

        static void RepairLoop(string root)
        {
            var broken = new Status { spotify_desktop = true, spotify_prefs = true, spotify_version = "1.2.3.4",
                cli_version = "2.46.7", marketplace_installed = true, marketplace_registered = true };
            broken.Classify();
            Check(Watcher.ShouldAttempt(broken), "first repair runs");
            Watcher.Record(broken);
            Check(!Watcher.ShouldAttempt(broken), "failed repair is not repeated");
            broken.spotify_version = "1.2.3.5";
            Check(Watcher.ShouldAttempt(broken), "new Spotify version is tried again");
            broken.spotify_version = "1.2.3.4";
            broken.latest_cli_version = "2.47.0";
            broken.Classify();
            Check(Watcher.ShouldAttempt(broken), "new CLI release is tried again");
            broken.latest_cli_version = null;
            broken.applied_to_spotify = true;
            broken.Classify();
            Watcher.Record(broken);
            broken.applied_to_spotify = false;
            broken.Classify();
            Check(Watcher.ShouldAttempt(broken), "a later removal is repaired after a success");

            string busy = Path.Combine(root, "busy.exe");
            string src = Path.Combine(root, "src.exe");
            File.WriteAllText(busy, "old");
            File.WriteAllText(src, "new-binary");
            Check(!Watcher.FilesEqual(src, busy), "files differ");
            var held = File.Open(busy, FileMode.Open, FileAccess.Read, FileShare.Read);
            var release = new Thread(() => { Thread.Sleep(300); held.Dispose(); });
            release.Start();
            Check(Watcher.CopyWhenFree(src, busy) && Watcher.FilesEqual(src, busy), "copies once old watcher releases file");
            release.Join();

            var held2 = File.Open(busy, FileMode.Open, FileAccess.Read, FileShare.Read);
            var release2 = new Thread(() => { Thread.Sleep(300); held2.Dispose(); });
            release2.Start();
            Check(Watcher.DeleteWhenFree(busy) && !File.Exists(busy), "waits for the old watcher to exit");
            release2.Join();
        }

        static void WatchChanges(string root)
        {
            Check(!Watcher.IsWatchedPath(null) && !Watcher.IsWatchedPath(""), "null/empty path safe");
            Check(Watcher.Listen(Path.Combine(root, "does-not-exist"), new AutoResetEvent(false)) == null, "missing dir returns null");

            bool ran = false;
            var worker = new Thread(() => Watcher.Exclusive(() => ran = true, 2000));
            Watcher.Exclusive(() => { worker.Start(); Thread.Sleep(100); });
            Check(worker.Join(3000) && ran, "watcher startup waits for the enabling window");

            // TryExclusive stops immediately when Stop is signaled while busy
            using (var stop = new ManualResetEvent(false))
            {
                ExclusiveResult res = ExclusiveResult.Ran;
                var waiter = new Thread(() => res = Watcher.TryExclusive(stop, delegate { }, 5000));
                Watcher.Exclusive(() => {
                    waiter.Start();
                    Thread.Sleep(100);
                    stop.Set();
                    Check(waiter.Join(2000) && res == ExclusiveResult.Stopped, "TryExclusive interrupted by stop");
                });
            }

            // TryExclusive returns Busy cleanly on timeout
            using (var stop = new ManualResetEvent(false))
            {
                ExclusiveResult res = ExclusiveResult.Ran;
                var waiter = new Thread(() => res = Watcher.TryExclusive(stop, delegate { }, 150));
                Watcher.Exclusive(() => {
                    waiter.Start();
                    Check(waiter.Join(2000) && res == ExclusiveResult.Busy, "TryExclusive returns Busy on contention");
                });
            }

            // Settle debounces bursts and stops promptly
            using (var stop = new ManualResetEvent(false))
            using (var changed = new AutoResetEvent(false))
            {
                var burst = new Thread(() => {
                    Thread.Sleep(80); changed.Set();
                    Thread.Sleep(80); changed.Set();
                });
                burst.Start();
                var sw = Stopwatch.StartNew();
                Check(Watcher.Settle(stop, changed, 200, 2000) && sw.ElapsedMilliseconds >= 300, "settle waits for quiet period");
                burst.Join();

                var stopper = new Thread(() => { Thread.Sleep(80); stop.Set(); });
                stopper.Start();
                Check(!Watcher.Settle(stop, changed, 2000, 5000), "settle cancels immediately on stop");
                stopper.Join();
            }

            using (var changed = new AutoResetEvent(false))
            using (Watcher.Listen(root, changed))
            {
                Fixture(root, "unrelated.txt");
                Check(!changed.WaitOne(150), "ignore unrelated changes");
                File.WriteAllText(Path.Combine(root, "Spotify.exe"), "in-place-update");
                Check(changed.WaitOne(3000), "detect in-place Spotify overwrite");
                changed.Reset();
                File.Move(Path.Combine(root, "Spotify.exe"), Path.Combine(root, "old.exe"));
                Check(changed.WaitOne(3000), "detect Spotify being replaced");
                changed.Reset();
                File.Delete(Path.Combine(root, @"Apps\xpui.spa"));
                Check(changed.WaitOne(3000), "detect patch changes");
            }
        }

        // A private copy of this test program acts as the CLI. It only records commands.
        static int FakeCli(string[] args)
        {
            string command = string.Join(" ", args.Where(a => a != "--bypass-admin" && a != "-n"));
            if (args.Contains("-n")) File.AppendAllText("quiet.txt", command + "\n");
            File.AppendAllText("commands.txt", command + "\n");
            if (command == "path userdata") Console.WriteLine(Environment.CurrentDirectory);
            if (command == "-v") Console.WriteLine("2.46.7");
            return File.Exists(command + ".fail") ? 1 : 0;
        }

        static void Commands(string root)
        {
            string exe = Path.Combine(root, "spicetify.exe");
            File.Copy(Application.ExecutablePath, exe);
            Check(Cli.UserData(exe) == root, "CLI user data");
            Check(Cli.Run(exe, "-v") == "2.46.7", "CLI version");
            var installer = new Installer(delegate { }, delegate { });
            Fixture(root, "color.ini", "[base]");
            installer.Configure(exe, Path.Combine(root, "marketplace"), Path.Combine(root, "color.ini"));
            Check(File.Exists(Path.Combine(root, @"CustomApps\marketplace\extension.js")), "Marketplace install");
            Check(File.Exists(Path.Combine(root, @"Themes\marketplace\color.ini")), "theme install");
            string commands = Path.Combine(root, "commands.txt");
            string calls = File.ReadAllText(commands);
            Check(calls.Contains("config custom_apps marketplace\n") && calls.Contains("inject_css 1 replace_colors 1"), "enable Marketplace");
            Check(!calls.Contains("config current_theme marketplace"), "keep custom theme");
            Fixture(root, "backup apply.fail");
            installer.Apply(exe, true);
            Check(File.ReadAllText(commands).EndsWith("restore\nbackup apply\napply\n"), "repair fallback");
            File.Delete(Path.Combine(root, "backup apply.fail"));
            Fixture(root, "apply.fail");
            var status = new Status { Exe = exe, spotify_desktop = true, spotify_prefs = true };
            installer.Execute(status, Operation.Reapply, false);
            Check(File.ReadAllText(commands).EndsWith("apply\nbackup apply\n"), "reapply fallback");
            File.Delete(Path.Combine(root, "apply.fail"));
            status.spotify_updated = true;
            installer.Execute(status, Operation.Reapply, false);
            Check(File.ReadAllText(commands).EndsWith("backup apply\n"), "reapply after Spotify update runs backup apply first");
            status.spotify_updated = false;
            status.BackupOutdated = true;
            installer.Execute(status, Operation.Reapply, false);
            Check(File.ReadAllText(commands).EndsWith("restore\nbackup apply\n"), "reapply with outdated backup restores first");
            status.BackupOutdated = false;
            installer.Execute(status, Operation.Restore, false);
            Check(File.ReadAllText(commands).EndsWith("restore\n"), "restore");
            Check(File.ReadAllText(Path.Combine(root, "quiet.txt")) ==
                "restore\nbackup apply\napply\napply\nbackup apply\nbackup apply\nrestore\nbackup apply\nrestore\n",
                "the CLI never restarts Spotify itself");
            Fixture(root, "restore.fail");
            try { installer.Execute(status, Operation.Restore, false); Check(false, "restore error missed"); }
            catch (InvalidOperationException) { Check(true, "restore failure reported"); }
        }

        [STAThread]
        static int Main(string[] args)
        {
            if (Path.GetFileName(Application.ExecutablePath) == "spicetify.exe") return FakeCli(args);
            string root = Directory.CreateDirectory(Path.Combine(Path.GetTempPath(), Guid.NewGuid().ToString("N"))).FullName;
            try
            {
                States();
                PatchDetection(root);
                Archives(root);
                WatchChanges(root);
                RepairLoop(root);
                Commands(root);
                SpotifyMigration();
                Interface();
                Console.WriteLine("Passed {0} checks.", count);
                return 0;
            }
            catch (Exception e) { Console.Error.WriteLine(e); return 1; }
            finally { Directory.Delete(root, true); }
        }
    }
}
