using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace SystemFactory.Desktop
{
    /// <summary>Shows the dashboard, and says what is wrong when there is none.</summary>
    internal sealed class MainWindow : Form
    {
        public static readonly Color Ground = Color.FromArgb(20, 24, 33);
        public static readonly Color Ink = Color.FromArgb(232, 236, 245);
        private const string WebViewPage = "https://developer.microsoft.com/microsoft-edge/webview2/";

        private readonly Places places;
        private readonly Label message = new Label();
        private readonly Button again = new Button();
        private readonly Button browser = new Button();
        private readonly TableLayoutPanel notice = new TableLayoutPanel();
        private readonly ToolStripMenuItem basalt = new ToolStripMenuItem { Alignment = ToolStripItemAlignment.Right, Visible = false };
        private WebView2 view;
        private Backend backend;
        private Uri home;
        private Task stopped = Task.FromResult(0); // the last backend, until it has ended
        private bool restarting, closing, closed, protectionChanged, choosing;

        public MainWindow(Places places, EventWaitHandle raise)
        {
            this.places = places;
            Text = Places.Product;
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            BackColor = Ground;
            ClientSize = new Size(Scaled(1440), Scaled(900));
            MinimumSize = new Size(Scaled(480), Scaled(480));
            StartPosition = FormStartPosition.CenterScreen;
            var menu = Menu_();
            notice.Dock = DockStyle.Fill;
            message.ForeColor = Ink;
            message.Font = new Font("Segoe UI", 11F);
            message.TextAlign = ContentAlignment.MiddleCenter;
            message.AutoSize = true;
            message.MaximumSize = new Size(Scaled(760), 0);
            message.Anchor = AnchorStyles.Bottom;
            message.Margin = new Padding(48, 48, 48, 20);
            var buttons = new FlowLayoutPanel { AutoSize = true, Anchor = AnchorStyles.Top };
            Style(again, "Start again", delegate { Restart(); });
            Style(browser, "Open in the browser", delegate { if (home != null) Open(home.AbsoluteUri); });
            buttons.Controls.AddRange(new Control[] { again, browser });
            notice.ColumnCount = 1;
            notice.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            notice.RowStyles.Add(new RowStyle(SizeType.Percent, 55));
            notice.RowStyles.Add(new RowStyle(SizeType.Percent, 45));
            notice.Controls.Add(message);
            notice.Controls.Add(buttons);
            Controls.Add(notice);
            Controls.Add(menu);
            MainMenuStrip = menu;
            Say("Starting…", false);
            Shown += delegate { Begin(); };
            ThreadPool.RegisterWaitForSingleObject(raise, delegate { OnWindow(BringBack); }, null, Timeout.Infinite, false);
        }

        /// <summary>Sizes are written for 96 dots per inch; text grows by itself.</summary>
        internal static int Scaled(int size)
        {
            using (var screen = Graphics.FromHwnd(IntPtr.Zero)) return (int)Math.Round(size * screen.DpiX / 96);
        }

        private MenuStrip Menu_()
        {
            var file = new ToolStripMenuItem("&File");
            file.DropDownItems.Add("&Add project…", null, delegate { Project(null); });
            file.DropDownItems.Add("&Setup…", null, delegate { Setup(); });
            file.DropDownItems.Add("Open &data folder", null, delegate { if (places.DataFolder != null) Open(places.DataFolder); });
            file.DropDownItems.Add("Open &log", null, delegate { if (File.Exists(places.LogFile)) Open(places.LogFile); });
            file.DropDownItems.Add(new ToolStripSeparator());
            file.DropDownItems.Add("E&xit", null, delegate { Close(); });
            var help = new ToolStripMenuItem("&Help");
            help.DropDownItems.Add("New &versions", null, delegate { Open("https://github.com/Whitesun123/system-factory/releases"); });
            help.DropDownItems.Add("&Third-party notices", null, delegate { Open(Path.Combine(places.App, "THIRD-PARTY-NOTICES.txt")); });
            help.DropDownItems.Add("&About", null, delegate
            {
                MessageBox.Show(this, Places.Product + " " + Application.ProductVersion + "\n\nProgram: " + places.App + "\nData: " +
                                places.DataFolder, "About", MessageBoxButtons.OK, MessageBoxIcon.Information);
            });
            var menu = new MenuStrip { BackColor = Ground, Renderer = new ToolStripProfessionalRenderer(new Dark()) };
            basalt.Click += delegate { AboutBasalt(); };
            menu.ShowItemToolTips = true;
            menu.Items.AddRange(new ToolStripItem[] { file, help, basalt });
            foreach (ToolStripMenuItem top in menu.Items)
            {
                top.ForeColor = Ink;
                foreach (ToolStripItem item in top.DropDownItems) item.ForeColor = Ink;
            }
            return menu;
        }

        /// <summary>The colours of the dashboard for the menu above it.</summary>
        private sealed class Dark : ProfessionalColorTable
        {
            private static readonly Color Raised = Color.FromArgb(30, 36, 49), Chosen = Color.FromArgb(46, 56, 77);
            public override Color ToolStripDropDownBackground { get { return Raised; } }
            public override Color ImageMarginGradientBegin { get { return Raised; } }
            public override Color ImageMarginGradientMiddle { get { return Raised; } }
            public override Color ImageMarginGradientEnd { get { return Raised; } }
            public override Color MenuBorder { get { return Chosen; } }
            public override Color MenuItemBorder { get { return Chosen; } }
            public override Color MenuItemSelected { get { return Chosen; } }
            public override Color MenuItemSelectedGradientBegin { get { return Chosen; } }
            public override Color MenuItemSelectedGradientEnd { get { return Chosen; } }
            public override Color MenuItemPressedGradientBegin { get { return Raised; } }
            public override Color MenuItemPressedGradientEnd { get { return Raised; } }
            public override Color SeparatorDark { get { return Chosen; } }
            public override Color SeparatorLight { get { return Raised; } }
        }

        private static void Style(Button b, string text, EventHandler click)
        {
            b.Text = text;
            b.AutoSize = true;
            b.Padding = new Padding(12, 4, 12, 4);
            b.BackColor = SystemColors.Control;
            b.Click += click;
        }

        // ---- the backend
        private void Begin()
        {
            if (places.DataFolder == null && !AskSetup()) Close();
            else StartBackend();
        }

        private void StartBackend()
        {
            home = null;
            if (!places.Given && !Directory.Exists(places.DataFolder))
            {
                // never begin again with an empty folder: it would look as if everything were lost
                Say("The data folder is not there:\n\n" + places.DataFolder + "\n\nIf it is on another drive, connect it and start again. " +
                    "To use another folder: File, Setup.", true);
                return;
            }
            Say("Starting…", false);
            basalt.Visible = false;
            var mine = new Backend(places);
            backend = mine;
            mine.Ready += delegate(string url) { OnWindow(delegate { if (backend == mine) Show_(url); }); };
            mine.Failed += delegate(string kind, string reason) { OnWindow(delegate { if (backend == mine) Problem(kind, reason); }); };
            mine.Basalt += delegate(string state, string detail) { OnWindow(delegate { if (backend == mine) ShowBasalt(state, detail); }); };
            try { mine.Start(); }
            catch (Exception e) { Problem("start", e.Message); }
        }

        /// <summary>What the backend said about the local model server, at the right end of the menu.</summary>
        private void ShowBasalt(string state, string detail)
        {
            basalt.Text = state == "starting" ? "Basalt: starting…" : state == "running" ? "Basalt: running"
                        : state == "elsewhere" ? "Basalt: running, not started here" : state == "late" ? "Basalt: no answer yet" : "Basalt: not running";
            basalt.ToolTipText = detail;
            basalt.Tag = state;
            basalt.Visible = true;
        }

        private void AboutBasalt()
        {
            if ((string)basalt.Tag != "failed") MessageBox.Show(this, basalt.ToolTipText, "Basalt", MessageBoxButtons.OK, MessageBoxIcon.Information);
            else if (MessageBox.Show(this, basalt.ToolTipText + "\n\nTry to start it again?", "Basalt", MessageBoxButtons.YesNo,
                                     MessageBoxIcon.Warning) == DialogResult.Yes && backend != null) backend.StartBasalt();
        }

        private async void Restart()
        {
            if (closing || restarting) return; // one that is under way uses the folder chosen last
            restarting = true;
            Say("Stopping…", false);
            try
            {
                await StopBackend();
                if (!closing) StartBackend();
            }
            catch (Exception e) { Problem("stop", e.Message); }
            finally { restarting = false; }
        }

        /// <summary>Whoever asks waits for the same end.</summary>
        private Task StopBackend()
        {
            Backend old = backend;
            backend = null;
            if (old != null) stopped = End(old);
            return stopped;
        }

        private static async Task End(Backend old)
        {
            try { await old.Stop(); }
            finally { old.Dispose(); }
        }

        private bool AskSetup()
        {
            using (var setup = new SetupWindow(places))
            {
                bool accepted = setup.ShowDialog(this) == DialogResult.OK;
                protectionChanged = accepted && setup.ProtectionChanged;
                return accepted;
            }
        }

        private void Setup()
        {
            if (closing) return;
            string before = Choices();
            if (AskSetup() && (protectionChanged || !string.Equals(before, Choices(), StringComparison.OrdinalIgnoreCase))) Restart();
        }

        /// <summary>Adds a project, or updates the named one, and tells the page.</summary>
        private void Project(string known)
        {
            if (closing || choosing || view == null || !view.Visible) return; // the backend prepares the data folder first
            choosing = true;
            try
            {
                using (var window = new ProjectWindow(places, known))
                {
                    window.ShowDialog(this);
                    if (window.Interrupted) CleanUp();
                    if (window.Result != null && view != null) view.CoreWebView2.PostWebMessageAsString("project:" + window.Result);
                }
            }
            finally { choosing = false; }
        }

        private async void CleanUp()
        {
            using (var commands = new Commands(places, this))
            {
                try { await commands.Run("clean", null); }
                catch (Exception) { } // the next start does it too
            }
        }

        /// <summary>The page may ask for two dialogs, and can name neither a folder nor a program.</summary>
        private void Heard(object sender, CoreWebView2WebMessageReceivedEventArgs e)
        {
            string text;
            if (!IsOurs(e.Source)) return;
            try { text = e.TryGetWebMessageAsString(); }
            catch (ArgumentException) { return; } // not a text
            if (text == "add-project") OnWindow(delegate { Project(null); });
            else if (Regex.IsMatch(text, @"\Aupdate-project:[a-z0-9][a-z0-9_-]{0,39}\z")) OnWindow(delegate { Project(text.Substring(15)); });
        }

        private string Choices()
        {
            return places.DataFolder + "\n" + places.Basalt + "\n" + places.BasaltConfig;
        }

        private void Problem(string kind, string reason)
        {
            string advice = "Your data is not affected.";
            if (kind == "newer-data")
                advice = "Install the newer version again. To go back for good, restore the backup that was made before the update: " +
                         "the steps are in the desktop guide.";
            else if (kind == "configuration")
                advice = "Correct the file " + Path.Combine(places.DataFolder, "system-factory.json") +
                         ". Earlier versions of it are in the configurations folder beside it.";
            basalt.Visible = false; // it ends with the backend
            Say(reason + "\n\n" + advice + "\n\nMore is in the log: File, Open log.", true);
        }

        private void Say(string text, bool offer)
        {
            message.Text = text;
            again.Visible = offer;
            browser.Visible = false;
            notice.Visible = true;
            if (view != null) view.Visible = false;
        }

        // ---- the page
        private async void Show_(string url)
        {
            home = new Uri(url);
            try
            {
                if (view == null)
                {
                    var made = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = Ground, Visible = false };
                    Controls.Add(made);
                    made.BringToFront();
                    var environment = await CoreWebView2Environment.CreateAsync(null, places.WebViewData);
                    await made.EnsureCoreWebView2Async(environment);
                    Restrict(made.CoreWebView2);
                    view = made;
                }
                if (closing || home == null) return;
                view.CoreWebView2.Navigate(home.AbsoluteUri);
                view.Visible = true;
                notice.Visible = false;
                view.Focus();
            }
            catch (WebView2RuntimeNotFoundException)
            {
                Say("This window needs the Microsoft Edge WebView2 Runtime, which is missing here.\n\n" + WebViewPage +
                    "\n\nUntil then you can use System Factory in your browser while this window stays open.", true);
                browser.Visible = true;
            }
            catch (Exception e)
            {
                Say("The page could not be shown: " + e.Message, true);
                browser.Visible = true;
            }
        }

        /// <summary>The window shows the dashboard and nothing else. Links lead to the person's own browser.</summary>
        private void Restrict(CoreWebView2 core)
        {
            core.Settings.AreDevToolsEnabled = false;
            core.Settings.AreHostObjectsAllowed = false;
            core.Settings.IsWebMessageEnabled = true; // see Heard
            core.WebMessageReceived += Heard;
            core.Settings.IsStatusBarEnabled = false;
            core.Settings.IsPasswordAutosaveEnabled = false;
            core.Settings.IsGeneralAutofillEnabled = false;
            core.PermissionRequested += delegate(object s, CoreWebView2PermissionRequestedEventArgs e) { e.State = CoreWebView2PermissionState.Deny; };
            core.NavigationStarting += delegate(object s, CoreWebView2NavigationStartingEventArgs e)
            {
                if (IsOurs(e.Uri)) return;
                e.Cancel = true;
                if (e.IsUserInitiated) OpenLink(e.Uri);
            };
            core.NewWindowRequested += delegate(object s, CoreWebView2NewWindowRequestedEventArgs e)
            {
                e.Handled = true;
                if (e.IsUserInitiated) OpenLink(e.Uri);
            };
            core.ProcessFailed += delegate(object s, CoreWebView2ProcessFailedEventArgs e)
            {
                if (e.ProcessFailedKind == CoreWebView2ProcessFailedKind.BrowserProcessExited)
                {
                    OnWindow(delegate
                    {
                        WebView2 broken = view;
                        Say("The part that shows the page ended unexpectedly. The backend is still running.", true);
                        view = null;
                        if (broken != null) { Controls.Remove(broken); broken.Dispose(); }
                    });
                }
                else if (e.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessExited) core.Reload();
            };
        }

        private bool IsOurs(string address)
        {
            Uri target;
            return home != null && Uri.TryCreate(address, UriKind.Absolute, out target)
                   && target.Scheme == home.Scheme && target.Authority == home.Authority;
        }

        private static void OpenLink(string address)
        {
            Uri target;
            // never a file or a program: the page also shows text written by models
            if (Uri.TryCreate(address, UriKind.Absolute, out target)
                && (target.Scheme == Uri.UriSchemeHttps || target.Scheme == Uri.UriSchemeHttp)) Open(target.AbsoluteUri);
        }

        internal static void Open(string target)
        {
            try { using (Process.Start(new ProcessStartInfo(target) { UseShellExecute = true })) { } }
            catch (System.ComponentModel.Win32Exception e) { MessageBox.Show(e.Message, Places.Product); }
        }

        // ---- the window
        private void OnWindow(Action action)
        {
            if (closed || !IsHandleCreated) return;
            try { BeginInvoke(action); }
            catch (InvalidOperationException) { } // it was closed in this moment
        }

        private void BringBack()
        {
            if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
            Activate();
        }

        protected override async void OnFormClosing(FormClosingEventArgs e)
        {
            base.OnFormClosing(e);
            if (closed) return;
            if (e.CloseReason == CloseReason.WindowsShutDown)
            {
                if (backend != null) backend.StopBriefly(); // whatever is left ends with the job
                return;
            }
            e.Cancel = true;
            if (closing) return;
            closing = true;
            Say("Closing. A running step may finish first; its workflow continues at the next start.", false);
            try { await StopBackend(); }
            catch (Exception) { } // the job ends what could not be stopped
            finally
            {
                closed = true;
                if (view != null) view.Dispose();
                BeginInvoke(new Action(Close));
            }
        }
    }
}
