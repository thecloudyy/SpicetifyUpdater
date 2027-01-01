using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading.Tasks;

namespace SpicetifyUpdater
{
    // Only the interactive setup buttons call this code. The watcher never replaces Spotify.
    static class SpotifySetup
    {
        internal const string Url = "https://download.scdn.co/SpotifySetup.exe";
        const string Family = "SpotifyAB.SpotifyMusic_zpdnekdrzrea0";

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
        static extern int GetPackagesByPackageFamily(string family, ref uint count, IntPtr names,
                                                      ref uint length, IntPtr buffer);

        internal static bool StoreInstalled()
        {
            uint count = 0, length = 0;
            int error = GetPackagesByPackageFamily(Family, ref count, IntPtr.Zero, ref length, IntPtr.Zero);
            // The sizing call returns ERROR_INSUFFICIENT_BUFFER when a package exists.
            if (error != 0 && error != 122) throw new Win32Exception(error);
            return count > 0;
        }

        static void PowerShell(string command, string failure, string file = null)
        {
            string shell = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe");
            var start = new ProcessStartInfo(shell, "-NoProfile -NonInteractive -Command \"& { $ErrorActionPreference = 'Stop'; " + command + " }\"") {
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardError = true,
                WorkingDirectory = Environment.SystemDirectory
            };
            // Use the inbox Appx and Security modules even when launched from PowerShell 7.
            start.EnvironmentVariables["PSModulePath"] = Path.Combine(Path.GetDirectoryName(shell), "Modules");
            // Paths are data, never interpolated into the command.
            if (file != null) start.EnvironmentVariables["SPOTIFY_SETUP_PATH"] = file;
            using (var process = Process.Start(start))
            {
                var error = process.StandardError.ReadToEndAsync();
                if (!process.WaitForExit(120000))
                {
                    try { process.Kill(); }
                    catch (InvalidOperationException) { }
                    catch (Win32Exception) { }
                    throw new TimeoutException(failure + " Windows timed out.");
                }
                error.Wait(3000);
                string stderr = error.IsCompleted ? error.Result.Trim() : "";
                if (process.ExitCode != 0) throw new InvalidOperationException(failure + "\n" + stderr);
            }
        }

        internal static void Verify(string file)
        {
            PowerShell(
                "$sig = Get-AuthenticodeSignature -LiteralPath $env:SPOTIFY_SETUP_PATH; " +
                "if ($sig.Status -ne 'Valid' -or $null -eq $sig.SignerCertificate -or $sig.SignerCertificate.GetNameInfo('SimpleName', $false) -ne 'Spotify AB') " +
                "{ throw 'Expected a valid signature from Spotify AB.' }",
                "Could not verify SpotifySetup.exe. Setup stopped.", file);
        }

        internal static void RemoveStore()
        {
            if (!StoreInstalled()) return;
            PowerShell(
                "Get-AppxPackage -Name 'SpotifyAB.SpotifyMusic' | " +
                "Where-Object { $_.PackageFamilyName -eq '" + Family + "' } | " +
                "ForEach-Object { Remove-AppxPackage -Package $_.PackageFullName }",
                "Could not remove Microsoft Store Spotify. Close Spotify and try again.");
            if (StoreInstalled()) throw new IOException("Store Spotify is still installed. Remove it in Windows Settings and retry.");
        }

        internal static void Switch(bool approved, Action verify, Func<bool> installed, Action remove, Action launch)
        {
            verify();
            if (installed())
            {
                if (!approved) throw new InvalidOperationException("Store Spotify was detected. Refresh and confirm the switch.");
                remove();
                if (installed()) throw new InvalidOperationException("Store Spotify is still installed. Setup stopped.");
            }
            launch();
        }

        static void Cleanup(string file)
        {
            try
            {
                File.Delete(file);
                Directory.Delete(Path.GetDirectoryName(file));
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }

        internal static void Install(bool approved, Action<string> log, Action<int, string> progress)
        {
            if (Locations.Elevated || File.Exists(Locations.Player))
                throw new InvalidOperationException("Spotify setup is no longer needed or the updater is elevated. Refresh and try again.");
            string dir = Directory.CreateDirectory(Path.Combine(Path.GetTempPath(), "Spotify-" + Guid.NewGuid().ToString("N"))).FullName;
            string file = Path.Combine(dir, "SpotifySetup.exe");
            Process installer = null;
            try
            {
                new Installer(log, progress).Download(Url, file, "Downloading Spotify Desktop", 0, 55);
                progress(60, "Verifying Spotify AB signature");
                // Keep the exact file read-locked between signature validation and launch.
                using (File.Open(file, FileMode.Open, FileAccess.Read, FileShare.Read))
                {
                    Switch(approved, () => { Verify(file); log("Verified Spotify AB signature."); }, StoreInstalled,
                        () => {
                            progress(75, "Removing Microsoft Store Spotify");
                            RemoveStore();
                            log("Removed Store Spotify for this Windows account.");
                        },
                        () => {
                            progress(95, "Starting Spotify setup");
                            installer = Process.Start(new ProcessStartInfo(file) { UseShellExecute = false, WorkingDirectory = dir });
                        });
                }
                log("Spotify setup started. Finish setup and sign in to Spotify.");
            }
            finally
            {
                if (installer == null) Cleanup(file);
                else Task.Run(() => {
                    using (installer) installer.WaitForExit();
                    Cleanup(file);
                });
            }
        }
    }
}
