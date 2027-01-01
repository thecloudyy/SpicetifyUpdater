using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace SpicetifyUpdater
{
    sealed class MainWindow : Form
    {
        static readonly Color Surface = Color.FromArgb(30, 33, 39);
        static readonly Color Subtle = Color.FromArgb(47, 51, 60);
        static readonly Color Muted = Color.FromArgb(174, 181, 193);
        static readonly Color Orange = Color.FromArgb(255, 141, 66);
        static readonly Color Green = Color.FromArgb(101, 221, 165);
        readonly Label title, description, cli, market, spotify, background, notice;
        readonly Button primary, repair, restore, uninstall, refresh, toggle, fixBackground, details, removeStore;
        readonly Timer setupTimer = new Timer { Interval = 2000 };
        DateTime setupDeadline;
        readonly TextBox activity;
        readonly CheckBox close;
        readonly ProgressBar bar;
        Status status;
        bool working, checking, expanded;
        int compactHeight, bgWidthWide, bgWidthNarrow;
        Rectangle toggleWide, toggleNarrow;

        T Place<T>(T item, Control parent, int x, int y, int width, int height) where T : Control
        {
            item.SetBounds(x, y, width, height);
            parent.Controls.Add(item);
            return item;
        }

        Label Caption(Control parent, string text, int x, int y, int width, int height,
                      Color color, float size = 10, bool bold = false)
        {
            return Place(new Label {
                Text = text, AutoEllipsis = true, TextAlign = ContentAlignment.MiddleLeft, ForeColor = color,
                Font = new Font("Segoe UI", size, bold ? FontStyle.Bold : FontStyle.Regular), UseMnemonic = false
            }, parent, x, y, width, height);
        }

        Button MakeButton(Control parent, string text, int x, int y, int width, int height, Action click)
        {
            var b = Place(new Button {
                Text = text, BackColor = Subtle, ForeColor = Color.White, Cursor = Cursors.Hand,
                FlatStyle = FlatStyle.Flat, UseVisualStyleBackColor = false
            }, parent, x, y, width, height);
            b.FlatAppearance.BorderSize = 0;
            b.Click += delegate {
                try { click(); }
                catch (Exception ex) { MessageBox.Show(this, ex.Message, Text, MessageBoxButtons.OK, MessageBoxIcon.Error); }
            };
            return b;
        }

        Label Component(Panel card, int x, int width, string name)
        {
            Caption(card, name, x, 111, width, 21, Muted, 9);
            return Caption(card, "...", x, 132, width, 28, ForeColor, 10, true);
        }

        internal MainWindow(bool autoRefresh = true)
        {
            SuspendLayout();
            AutoScaleDimensions = new SizeF(96, 96);
            AutoScaleMode = AutoScaleMode.Dpi;
            Text = "Spicetify Updater";
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            StartPosition = FormStartPosition.CenterScreen;
            FormBorderStyle = FormBorderStyle.FixedSingle;
            MaximizeBox = false;
            BackColor = Color.FromArgb(18, 20, 25);
            ForeColor = Color.FromArgb(241, 243, 247);
            Font = new Font("Segoe UI", 10);
            ClientSize = new Size(538, 512);
            AutoScroll = true;
            Place(new PictureBox { Image = Icon != null ? Icon.ToBitmap() : null, SizeMode = PictureBoxSizeMode.Zoom }, this, 19, 17, 38, 38);
            Caption(this, Text, 63, 14, 244, 42, ForeColor, 16, true);
            MakeButton(this, "Help", 351, 20, 62, 32, () => Process.Start("https://spicetify.app/docs/getting-started"));
            refresh = MakeButton(this, "Refresh", 421, 20, 93, 32, Reload);

            var card = Place(new Panel { BackColor = Surface }, this, 24, 73, 490, 178);
            title = Caption(card, "Checking your installation", 16, 10, 458, 36, Orange, 15, true);
            description = Caption(card, "Looking for Spotify and Spicetify on this PC.", 17, 46, 456, 48, Muted);
            Place(new Panel { BackColor = Subtle }, card, 20, 103, 450, 1);
            cli = Component(card, 17, 126, "Spicetify CLI");
            market = Component(card, 152, 156, "Marketplace");
            spotify = Component(card, 312, 165, "Spotify");

            primary = MakeButton(this, "Checking...", 24, 267, 490, 44, Primary);
            primary.BackColor = Orange;
            primary.ForeColor = BackColor;
            primary.Font = new Font("Segoe UI", 11, FontStyle.Bold);
            repair = MakeButton(this, "Repair", 24, 321, 149, 36, () => Run(Operation.Repair));
            restore = MakeButton(this, "Restore Spotify", 183, 321, 172, 36, () => Run(Operation.Restore));
            uninstall = MakeButton(this, "Uninstall", 365, 321, 149, 36, () => Run(Operation.Uninstall));
            uninstall.ForeColor = Color.FromArgb(255, 156, 152);
            close = Place(new CheckBox { Text = "Close and reopen Spotify automatically", Checked = true },
                          this, 25, 365, 484, 29);
            var panel = Place(new Panel { BackColor = Surface }, this, 24, 404, 490, 59);
            Caption(panel, "Background updates", 14, 6, 286, 24, ForeColor, 10, true);
            background = Caption(panel, "Checking startup settings...", 14, 29, 358, 22, Muted, 9);
            fixBackground = MakeButton(panel, "Fix", 306, 13, 78, 33, EnableBackground);
            fixBackground.BackColor = Orange;
            fixBackground.ForeColor = BackColor;
            fixBackground.Font = new Font("Segoe UI", 9.5f, FontStyle.Bold);
            fixBackground.Visible = false;
            toggle = MakeButton(panel, "Enable", 379, 13, 97, 33, Toggle);
            bar = Place(new ProgressBar { Visible = false }, this, 24, 470, 490, 4);
            notice = Caption(this, "", 22, 478, 376, 25, Muted, 9);
            removeStore = MakeButton(this, "Remove Store edition", 24, 473, 176, 31, RemoveStore);
            removeStore.Visible = false;
            setupTimer.Tick += delegate { CheckSetup(); };
            Disposed += delegate { setupTimer.Dispose(); };
            details = MakeButton(this, "View log", 410, 473, 104, 31, Expand);
            details.BackColor = BackColor;
            details.ForeColor = Muted;
            activity = Place(new TextBox {
                ReadOnly = true, Multiline = true, ScrollBars = ScrollBars.Vertical, Visible = false,
                BorderStyle = BorderStyle.None, Font = new Font("Consolas", 9), BackColor = Surface, ForeColor = ForeColor
            }, this, 24, 518, 490, 150);
            ResumeLayout(true);
            int gap = Math.Max(4, (panel.ClientSize.Width - toggle.Right) / 2);
            toggleWide = toggle.Bounds;
            toggleNarrow = new Rectangle(fixBackground.Right + gap, toggleWide.Top,
                                         toggleWide.Right - (fixBackground.Right + gap), toggleWide.Height);
            bgWidthWide = toggleWide.Left - background.Left - gap;
            bgWidthNarrow = fixBackground.Left - background.Left - gap;
            EnabledActions();
            Shown += delegate { compactHeight = ClientSize.Height; if (autoRefresh) Reload(); };
            FormClosing += (sender, e) => { if (working) { e.Cancel = true; notice.Text = "Please wait until the operation finishes."; } };
        }

        void Expand()
        {
            expanded = !expanded;
            details.Text = expanded ? "Hide log" : "View log";
            activity.Visible = expanded;
            var screen = Screen.FromControl(this).WorkingArea;
            int wanted = expanded ? activity.Bottom + primary.Left : compactHeight;
            int frame = Height - ClientSize.Height;
            ClientSize = new Size(ClientSize.Width, Math.Min(wanted, screen.Height - frame));
            if (Bottom > screen.Bottom) Top = Math.Max(screen.Top, screen.Bottom - Height);
        }

        void Log(string message)
        {
            if (IsDisposed || !IsHandleCreated) return;
            if (InvokeRequired)
            {
                try { BeginInvoke(new Action<string>(Log), message); }
                catch (InvalidOperationException) { }
                return;
            }
            if (activity.TextLength > 65536) activity.Clear();
            activity.AppendText(message + Environment.NewLine);
        }

        void Progress(int percent, string message)
        {
            if (IsDisposed || !IsHandleCreated) return;
            try
            {
                BeginInvoke(new Action(() => {
                    if (IsDisposed) return;
                    bar.Value = Math.Max(bar.Minimum, Math.Min(bar.Maximum, percent));
                    notice.Text = message;
                }));
            }
            catch (InvalidOperationException) { }
        }

        void EnabledActions()
        {
            bool ready = !working && status != null;
            primary.Enabled = ready;
            repair.Enabled = ready && status.Ready && !status.uac_elevated;
            restore.Enabled = ready && status.cli_installed && status.spotify_desktop;
            uninstall.Enabled = ready && !status.uac_elevated && (status.Exe != null || status.marketplace_installed);
            toggle.Enabled = ready && !status.uac_elevated;
            fixBackground.Enabled = ready && !status.uac_elevated;
            close.Enabled = !working;
            refresh.Enabled = !checking && !working;
            bar.Visible = working;
            removeStore.Visible = ready && !status.uac_elevated && status.spotify_desktop && status.spotify_store;
            notice.Visible = !removeStore.Visible;
        }

        static void ShowComponent(Label label, string value, bool ok)
        {
            label.Text = value;
            label.ForeColor = ok ? Green : Muted;
        }

        void RenderBackground(Status s)
        {
            bool hasBackground = s.background_updater_installed || s.background_updater_running ||
                                 s.background_updater_startup_disabled || s.BackgroundEntryPresent;
            bool showFix = false;
            string fixText = "Fix";
            if (s.background_updater_running && s.background_updater_installed && !s.background_updater_outdated)
            {
                background.Text = "Active. Watches Spotify and checks every 30 min.";
                background.ForeColor = Green;
                toggle.Text = "Remove";
            }
            else if (s.background_updater_startup_disabled)
            {
                background.Text = "Disabled in Windows Startup. Click Fix to enable.";
                background.ForeColor = Orange;
                showFix = true;
                fixText = "Fix";
                toggle.Text = "Remove";
            }
            else if (s.background_updater_running && s.background_updater_outdated)
            {
                background.Text = "Older version running. Update to refresh.";
                background.ForeColor = Orange;
                showFix = true;
                fixText = "Update";
                toggle.Text = "Remove";
            }
            else if (s.background_updater_running && !s.background_updater_installed)
            {
                background.Text = "Running without startup entry. Click Fix.";
                background.ForeColor = Orange;
                showFix = true;
                fixText = "Fix";
                toggle.Text = "Remove";
            }
            else if (hasBackground)
            {
                background.Text = "Not running. Click Start to restart it.";
                background.ForeColor = Orange;
                showFix = true;
                fixText = "Start";
                toggle.Text = "Remove";
            }
            else
            {
                background.Text = "Off. Automatic updates and repairs at sign-in.";
                background.ForeColor = Muted;
                toggle.Text = "Enable";
            }
            fixBackground.Text = fixText;
            fixBackground.Visible = showFix;
            if (showFix)
            {
                background.Width = bgWidthNarrow;
                toggle.Bounds = toggleNarrow;
            }
            else
            {
                background.Width = bgWidthWide;
                toggle.Bounds = toggleWide;
            }
        }

        internal void Render(Status s)
        {
            status = s;
            ShowComponent(cli, s.cli_installed ? "v" + s.cli_version : "Missing", s.cli_installed);
            ShowComponent(market, !s.marketplace_installed ? "Missing" : !s.marketplace_registered ? "Disabled" :
                s.marketplace_version == null ? "Installed" : "v" + s.marketplace_version, s.marketplace_installed && s.marketplace_registered);
            ShowComponent(spotify, s.Ready ? s.spotify_version ?? "Desktop" : s.spotify_desktop ? "Open once" :
                s.spotify_store ? "Store edition" : "Missing", s.Ready);
            RenderBackground(s);
            title.ForeColor = Orange;
            if (s.uac_elevated)
                Display("Administrator mode", "Reopen as a regular user to manage your installation.", "Reopen normally");
            else if (!s.spotify_desktop && setupTimer.Enabled)
                Display("Spotify setup started", "Finish setup and sign in to Spotify. This window will update automatically.", "Check installation");
            else if (!s.spotify_desktop && s.spotify_store)
                Display("Microsoft Store edition detected", "Spicetify needs Spotify Desktop. Switch editions using the installer from Spotify.", "Switch to Spotify Desktop");
            else if (!s.spotify_desktop)
                Display("Spotify Desktop is missing", "Download and run Spotify’s signed desktop installer directly from this app.", "Install Spotify Desktop");
            else if (!s.spotify_prefs)
                Display("Open Spotify once", "Sign in to Spotify to create your preferences. Then return here to install Spicetify.", "Open Spotify");
            else if (s.state == "not_installed")
                Display("Ready to install", "Install Spicetify CLI and Marketplace together to customize Spotify.", "Install Spicetify");
            else if (s.state == "incomplete")
                Display("Incomplete installation", "Finish setting up the CLI and enabling Marketplace in Spotify.", "Complete installation");
            else if (s.state == "update_available")
                Display("Update available", "Latest releases   /   CLI " + (s.latest_cli_version ?? "unknown") +
                    "    Marketplace " + (s.latest_marketplace_version ?? "unknown"), "Update Spicetify");
            else if (s.state == "not_applied")
                Display(s.spotify_updated ? "Spotify was updated" : "Spicetify is inactive",
                    "Reapply your existing setup to restore Marketplace and your theme.", "Reapply to Spotify");
            else
            {
                Display(s.latest_cli_version == null || s.latest_marketplace_version == null || s.marketplace_version == null ? "Spicetify is active" : "Up to date",
                    "Spicetify CLI and Marketplace are active in Spotify.", "Reapply to Spotify");
                title.ForeColor = Green;
            }
            EnabledActions();
        }

        void Display(string headline, string body, string action)
        {
            title.Text = headline;
            description.Text = body;
            primary.Text = action;
        }

        int generation;

        async void Reload()
        {
            int id = ++generation;
            checking = true;
            status = null;
            EnabledActions();
            notice.Text = "Reading local installation...";
            try
            {
                var local = await Task.Run(() => Status.Local());
                if (IsDisposed || id != generation) return;
                if (local.Ready) setupTimer.Stop();
                Render(local);
                if (!local.Ready)
                {
                    notice.Text = setupTimer.Enabled ? "Waiting for Spotify..." : "Spotify Desktop is required for Spicetify.";
                    return;
                }
                notice.Text = "Checking releases...";
                var remote = await Task.Run(() => local.WithReleases());
                if (IsDisposed || id != generation) return;
                Render(remote);
                if (remote.network_error != null) Log(remote.network_error);
                notice.Text = remote.network_error != null ? "Release check incomplete. See log." :
                    "Latest CLI " + remote.latest_cli_version + "    /    Marketplace " + remote.latest_marketplace_version;
            }
            catch (Exception ex)
            {
                if (IsDisposed || id != generation) return;
                status = null;
                notice.Text = "Check failed. See log and refresh.";
                Log(ex.Message);
            }
            finally
            {
                if (id == generation && !IsDisposed) { checking = false; EnabledActions(); }
            }
        }

        void Primary()
        {
            try
            {
                if (status.uac_elevated)
                {
                    using (Process.Start(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "explorer.exe"),
                                         "\"" + Application.ExecutablePath + "\"")) { }
                    Close();
                }
                else if (!status.spotify_desktop && setupTimer.Enabled)
                {
                    setupTimer.Stop();
                    Reload();
                }
                else if (!status.spotify_desktop)
                {
                    bool store = status.spotify_store;
                    if (store && !Confirm("Remove Microsoft Store Spotify for this Windows account and run Spotify’s desktop installer?\n\n" +
                        "Spotify may close. You may lose offline downloads and local settings and need to sign in again.\n\n" +
                        "The installer will be downloaded and verified before removal.")) return;
                    Work(() => SpotifySetup.Install(store, Log, Progress), WaitForSpotify);
                }
                else if (!status.spotify_prefs)
                {
                    using (Process.Start(new ProcessStartInfo(Locations.Player) {
                        UseShellExecute = true, WorkingDirectory = Locations.Spotify
                    })) { }
                    WaitForSpotify();
                }
                else Run(status.state == "up_to_date" || status.state == "not_applied" ? Operation.Reapply : Operation.Install);
            }
            catch (Exception ex) { MessageBox.Show(this, ex.Message, Text); }
        }

        void WaitForSpotify()
        {
            setupDeadline = DateTime.UtcNow.AddMinutes(5);
            setupTimer.Start();
        }

        void CheckSetup()
        {
            if (working || checking || status == null) return;
            if (DateTime.UtcNow >= setupDeadline)
            {
                setupTimer.Stop();
                Reload();
            }
            else if (File.Exists(Locations.Player) && (!status.spotify_desktop || File.Exists(Path.Combine(Locations.Spotify, "prefs"))))
                Reload();
        }

        void RemoveStore()
        {
            if (!Confirm("Keep Spotify Desktop and remove Microsoft Store Spotify for this Windows account?\n\n" +
                "The Store app may close and its offline downloads and local settings may be lost.")) return;
            Work(() => { SpotifySetup.RemoveStore(); Log("Removed the Microsoft Store edition."); });
        }

        bool Confirm(string message)
        {
            return MessageBox.Show(this, message, Text, MessageBoxButtons.YesNo, MessageBoxIcon.Warning,
                                   MessageBoxDefaultButton.Button2) == DialogResult.Yes;
        }

        void Run(Operation op)
        {
            if (op == Operation.Uninstall && !Confirm("Restore Spotify, disable background updates and delete Spicetify, Marketplace, " +
                "themes and settings in the default and legacy Spicetify folders?")) return;
            bool stop = op == Operation.Restore && (status.background_updater_installed || status.background_updater_running || status.BackgroundEntryPresent);
            if (stop && !Confirm("Disable background updates and restore Spotify? This keeps the watcher from immediately reapplying Spicetify.")) return;
            bool autoClose = close.Checked;
            Work(() => {
                if (stop) Watcher.Disable();
                new Installer(Log, Progress).Execute(status, op, autoClose);
            }, stopBeforeWork: stop || op == Operation.Uninstall);
        }

        void EnableBackground()
        {
            Work(() => {
                Watcher.Enable();
                Log("Background updates enabled.");
            }, stopBeforeWork: true);
        }

        void Toggle()
        {
            bool remove = status.background_updater_installed || status.background_updater_running ||
                          status.background_updater_startup_disabled || status.BackgroundEntryPresent;
            Work(() => {
                if (remove) Watcher.Disable(); else Watcher.Enable();
                Log(remove ? "Background updates disabled." : "Background updates enabled.");
            }, stopBeforeWork: remove);
        }

        async void Work(Action action, Action onSuccess = null, bool stopBeforeWork = false)
        {
            ++generation;
            checking = false;
            working = true;
            bar.Value = 0;
            notice.Text = "Working...";
            EnabledActions();
            try
            {
                await Task.Run(() => {
                    if (stopBeforeWork) Watcher.RequestStop();
                    Watcher.Exclusive(action, 5000);
                });
                if (onSuccess != null) onSuccess();
            }
            catch (Exception ex)
            {
                Log(ex.Message);
                if (!expanded) Expand();
                MessageBox.Show(this, ex.Message, Text, MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
            finally { working = false; Reload(); }
        }
    }
}
