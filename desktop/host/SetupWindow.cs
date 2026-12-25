using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace SystemFactory.Desktop
{
    /// <summary>First start: where the data goes, and what this computer still needs.</summary>
    internal sealed class SetupWindow : Form
    {
        private static readonly Dictionary<string, string> Sources = new Dictionary<string, string>
        {
            { "git", "https://git-scm.com/downloads/win" },
            { "docker", "https://docs.docker.com/desktop/setup/install/windows-install/" }
        };

        private readonly Places places;
        private readonly TextBox folder = new TextBox(), basalt = new TextBox(), basaltConfig = new TextBox();
        private readonly TableLayoutPanel list = new TableLayoutPanel();
        private readonly TextBox output = new TextBox();
        private readonly RadioButton builtIn = new RadioButton(), docker = new RadioButton();
        private readonly Dictionary<string, List<Control>> rows = new Dictionary<string, List<Control>>();
        private bool dockerReady, imageReady, working;
        private readonly Button build = new Button(), check = new Button(), start = new Button();
        private readonly Job job = new Job(); // closing this window also ends a build that is under way

        private readonly Button cancel = new Button { Text = "Cancel", DialogResult = DialogResult.Cancel };
        private readonly List<Label> texts = new List<Label>(); // as wide as the window allows
        private string checkedText, checkedFolder; // the data folder that `stored` belongs to
        private string stored = "";   // its protection, "" for none

        /// <summary>The backend reads the choice only when it starts.</summary>
        public bool ProtectionChanged { get; private set; }

        public SetupWindow(Places places)
        {
            this.places = places;
            Text = "Set up System Factory";
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            Font = new Font("Segoe UI", 9.5F);
            Rectangle screen = Screen.FromPoint(Cursor.Position).WorkingArea;
            ClientSize = new Size(Math.Min(MainWindow.Scaled(680), screen.Width - MainWindow.Scaled(40)),
                                  Math.Min(MainWindow.Scaled(800), screen.Height - MainWindow.Scaled(60)));
            MinimumSize = new Size(MainWindow.Scaled(480), MainWindow.Scaled(320));
            StartPosition = FormStartPosition.CenterParent;
            ShowInTaskbar = false;
            MaximizeBox = MinimizeBox = false;
            var page = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(20, 20, 20, 4), ColumnCount = 1, AutoScroll = true };
            page.Controls.Add(Words("The data folder holds workflows, repositories, settings and the database. Updates and uninstalling leave it alone."));
            page.Controls.Add(PathRow(folder, places.DataFolder ?? places.DefaultData, "Data folder", ChooseFolder));
            page.Controls.Add(Words("Local models, optional: Basalt then starts and stops with this window. Leave both empty to start it yourself or to do without."));
            page.Controls.Add(PathRow(basalt, places.Basalt ?? "", "Basalt program", delegate { return ChooseFile("Basalt|basalt.exe|Programs|*.exe", basalt); }));
            page.Controls.Add(PathRow(basaltConfig, places.BasaltConfig ?? "", "Basalt configuration",
                                      delegate { return ChooseFile("Basalt configuration|*.json", basaltConfig); }));
            page.Controls.Add(Words("Protection: code written by a model runs only while it is locked in. Choose what locks it in. " +
                                    "You still approve every change yourself. The choice counts for new workflows."));
            var choices = new TableLayoutPanel { AutoSize = true, Dock = DockStyle.Fill, ColumnCount = 1 }; // one group for the arrow keys
            Choice(choices, builtIn, "Built into Windows: nothing to install or start",
                "For your own projects and for models you chose yourself. The code cannot reach your files, the network or other programs.\n" +
                "Risk: it shares Windows with everything else, so a security hole in Windows could let it out. It can see Windows' own files and " +
                "which programs are installed.");
            Choice(choices, docker, "Docker: stronger, needs Docker Desktop to be running",
                "For projects or models that you do not trust. The code runs in a separate Linux system with a second wall around it.\n" +
                "Risk: much smaller, but no protection is perfect. Programs that need Windows cannot be tested in it.");
            page.Controls.Add(choices);
            builtIn.Enabled = docker.Enabled = false; // until it is known what the folder has
            builtIn.CheckedChanged += delegate { ShowWhatIsNeeded(); };
            page.Controls.Add(Words("What this computer offers:"));
            list.AutoSize = true;
            list.ColumnCount = 3;
            list.Dock = DockStyle.Fill;
            page.Controls.Add(list);
            output.Multiline = output.ReadOnly = true;
            output.ScrollBars = ScrollBars.Vertical;
            output.Font = new Font("Consolas", 8.5F);
            output.Dock = DockStyle.Fill;
            output.AccessibleName = "Output of the image build";
            output.MinimumSize = new Size(0, MainWindow.Scaled(140));
            output.Visible = false;
            page.Controls.Add(output);
            page.Controls.Add(Words("Models and cloud providers are chosen later, on the Configuration page. Keys go into Windows Credential Manager."));
            foreach (Control c in page.Controls) page.RowStyles.Add(new RowStyle(c == output ? SizeType.Percent : SizeType.AutoSize, 100));
            Controls.Add(page);
            Controls.Add(Buttons()); // outside the part that scrolls: always in reach
            page.ClientSizeChanged += delegate { Fit(page); };
            Fit(page);
            Shown += async delegate { await Check(); };
        }

        private void Fit(Control page)
        {
            int width = Math.Max(MainWindow.Scaled(200), page.ClientSize.Width - page.Padding.Horizontal - MainWindow.Scaled(40));
            foreach (Label text in texts) text.MaximumSize = new Size(width, 0);
        }

        private void Choice(TableLayoutPanel box, RadioButton button, string name, string about)
        {
            button.Text = name;
            button.AutoSize = true;
            button.Font = new Font("Segoe UI", 9.5F, FontStyle.Bold);
            button.AccessibleDescription = about;
            var text = Words(about);
            text.Margin = new Padding(22, 0, 3, 4);
            box.Controls.Add(button);
            box.Controls.Add(text);
        }

        /// <summary>Docker's rows matter only with Docker.</summary>
        private void ShowWhatIsNeeded()
        {
            foreach (string id in new[] { "docker", "sandbox" })
                if (rows.ContainsKey(id)) foreach (Control c in rows[id]) c.Visible = docker.Checked;
            build.Visible = docker.Checked;
            build.Enabled = check.Enabled && dockerReady && !imageReady;
        }

        private Label Words(string text)
        {
            var label = new Label { Text = text, AutoSize = true, MaximumSize = new Size(MainWindow.Scaled(600), 0), Margin = new Padding(3, 8, 3, 4) };
            texts.Add(label);
            return label;
        }

        private Control PathRow(TextBox box, string value, string name, Func<string> choose)
        {
            var row = new TableLayoutPanel { AutoSize = true, Dock = DockStyle.Fill, ColumnCount = 3 };
            row.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, MainWindow.Scaled(150)));
            row.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            row.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            box.Text = value;
            box.Dock = DockStyle.Fill;
            box.ReadOnly = places.Given;
            box.AccessibleName = name;
            var browse = new Button { Text = "Browse…", AutoSize = true, Enabled = !places.Given, AccessibleName = "Browse: " + name };
            browse.Click += delegate { box.Text = choose() ?? box.Text; };
            row.Controls.Add(new Label { Text = name, AutoSize = true, Anchor = AnchorStyles.Left });
            row.Controls.Add(box);
            row.Controls.Add(browse);
            return row;
        }

        private string ChooseFolder()
        {
            using (var dialog = new FolderBrowserDialog { Description = "Data folder", SelectedPath = folder.Text })
                return dialog.ShowDialog(this) == DialogResult.OK ? dialog.SelectedPath : null;
        }

        private string ChooseFile(string kinds, TextBox current)
        {
            using (var dialog = new OpenFileDialog { Filter = kinds, Title = current.AccessibleName })
                return dialog.ShowDialog(this) == DialogResult.OK ? dialog.FileName : null;
        }

        /// <summary>The same text means the folder that was checked, also after something has been put into it.</summary>
        private string ChosenFolder()
        {
            if (places.Given) return places.DataFolder;
            return checkedFolder != null && folder.Text == checkedText ? checkedFolder : places.Resolve(folder.Text);
        }

        /// <summary>Looks at the paths and returns what stores them. Nothing is stored before the protection is.</summary>
        private Action Paths(string data)
        {
            if (places.Given) return delegate { };
            string program = Places.AcceptFile(basalt.Text, ".exe", "The Basalt program");
            string settings = Places.AcceptFile(basaltConfig.Text, ".json", "The Basalt configuration");
            if ((program == "") != (settings == ""))
                throw new ArgumentException("Choose both the Basalt program and its configuration file, or leave both empty.");
            return delegate { places.Save(data, program, settings); };
        }

        private Control Buttons()
        {
            var row = new FlowLayoutPanel { AutoSize = true, Dock = DockStyle.Bottom, Padding = new Padding(16, 4, 16, 12), FlowDirection = FlowDirection.RightToLeft };
            start.Text = places.DataFolder == null ? "Start" : "Save";
            build.Text = "Build sandbox image";
            check.Text = "Check again";
            foreach (Button b in new[] { start, cancel, build, check }) { b.AutoSize = true; b.Padding = new Padding(8, 2, 8, 2); row.Controls.Add(b); }
            start.Enabled = build.Enabled = false;
            start.Click += async delegate { await Accept_(); };
            build.Click += async delegate { await Build(); };
            check.Click += async delegate { await Check(); };
            CancelButton = cancel;
            AcceptButton = start;
            return row;
        }

        private async Task Accept_()
        {
            try
            {
                string data = ChosenFolder();
                Action save = Paths(data);
                string choice = builtIn.Checked ? "appcontainer" : "docker";
                if (!string.Equals(data, checkedFolder, StringComparison.OrdinalIgnoreCase))
                {
                    await Check();
                    if (IsDisposed || !start.Enabled) return;
                    if ((docker.Checked ? "docker" : "appcontainer") != choice)
                    {
                        MessageBox.Show(this, "This data folder already uses the other protection, which is now selected. " +
                                        "Continue with it, or choose again.", "Protection", MessageBoxButtons.OK, MessageBoxIcon.Information);
                        return;
                    }
                }
                Places.Prepare(data);
                Work(true);
                string problem = Json.Text(Json.Read(await Run("protect " + choice + " --seen " + (stored == "" ? "none" : stored), null, data)), "problem");
                if (problem != "") throw new InvalidOperationException(problem);
                save();
                ProtectionChanged = choice != stored;
                Work(false);
                DialogResult = DialogResult.OK;
            }
            catch (Exception e) // whatever is wrong with a path, the person can choose another one
            {
                if (IsDisposed) return;
                Work(false);
                MessageBox.Show(this, e.Message, "This cannot be used", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
        }

        /// <summary>While the choice is stored nothing else can be pressed, and the window stays: it would not know the result.</summary>
        private void Work(bool on)
        {
            working = UseWaitCursor = on;
            start.Enabled = check.Enabled = cancel.Enabled = builtIn.Enabled = docker.Enabled = !on;
            ShowWhatIsNeeded();
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (working && e.CloseReason == CloseReason.UserClosing) e.Cancel = true;
            base.OnFormClosing(e);
        }

        private async Task Check()
        {
            check.Enabled = start.Enabled = build.Enabled = false;
            list.Controls.Clear();
            list.Controls.Add(Words("Checking…"));
            string answer = "";
            string problem = null, data = null, text = folder.Text;
            builtIn.Enabled = docker.Enabled = false;
            try
            {
                data = ChosenFolder();
                answer = await Run("check", null, data);
            }
            catch (Exception e) { problem = e.Message; }
            if (IsDisposed) return;
            list.Controls.Clear();
            rows.Clear();
            check.Enabled = true;
            bool usable = true;
            dockerReady = imageReady = false;
            try
            {
                if (problem != null) throw new InvalidOperationException(problem);
                Dictionary<string, object> read = Json.Read(answer);
                if (data != checkedFolder)
                {
                    // an existing folder keeps what it has; a new one begins with what needs nothing else
                    stored = Json.Text(read, "protection");
                    if (stored != "" || checkedFolder == null) (stored == "docker" ? docker : builtIn).Checked = true;
                    checkedFolder = data;
                }
                checkedText = text;
                foreach (object item in (object[])read["checks"])
                {
                    var found = (Dictionary<string, object>)item;
                    bool ok = (bool)found["ok"];
                    string id = Json.Text(found, "id");
                    if ((bool)found["required"] && !ok) usable = false;
                    if (id == "docker") dockerReady = ok;
                    if (id == "sandbox") imageReady = ok;
                    Row(id, found, ok);
                }
            }
            catch (Exception e)
            {
                usable = false;
                list.Controls.Add(Words("The check did not finish: " + e.Message));
            }
            start.Enabled = usable;
            builtIn.Enabled = docker.Enabled = checkedFolder != null;
            ShowWhatIsNeeded();
        }

        private void Row(string id, Dictionary<string, object> found, bool ok)
        {
            int first = list.Controls.Count;
            list.Controls.Add(new Label
            {
                Text = (ok ? "✓ " : "✗ ") + Json.Text(found, "name") + (ok ? ": ready" : ": missing"),
                AutoSize = true, Font = new Font(Font, FontStyle.Bold), ForeColor = ok ? Color.DarkGreen : Color.Firebrick, Margin = new Padding(3, 6, 8, 3)
            });
            list.Controls.Add(new Label
            {
                Text = Json.Text(found, "detail") + "\n" + Json.Text(found, "purpose"), AutoSize = true, MaximumSize = new Size(MainWindow.Scaled(360), 0),
                Margin = new Padding(3, 6, 8, 3)
            });
            string source;
            if (!ok && Sources.TryGetValue(id, out source))
            {
                var link = new LinkLabel { Text = "Download", AutoSize = true, Margin = new Padding(3, 6, 3, 3) };
                link.LinkClicked += delegate { MainWindow.Open(source); };
                list.Controls.Add(link);
            }
            else list.Controls.Add(new Label { AutoSize = true });
            rows[id] = new List<Control>();
            for (int i = first; i < list.Controls.Count; i++) rows[id].Add(list.Controls[i]);
        }

        private async Task Build()
        {
            output.Clear();
            output.Visible = true;
            ((ScrollableControl)output.Parent).ScrollControlIntoView(output);
            check.Enabled = start.Enabled = build.Enabled = false;
            try { await Run("build-image", delegate(string line) { output.AppendText(line + "\r\n"); }); }
            catch (Exception e) { output.AppendText(e.Message); }
            if (!IsDisposed) await Check();
        }

        /// <summary>Runs one action and returns its last line. `each` gets every line, on this window's thread.</summary>
        private Task<string> Run(string action, Action<string> each, string data = null)
        {
            var done = new TaskCompletionSource<string>();
            var process = new Process { StartInfo = Backend.Command(places, action, data), EnableRaisingEvents = true };
            string last = "", complaint = "";
            DataReceivedEventHandler read = delegate(object s, DataReceivedEventArgs e)
            {
                if (string.IsNullOrEmpty(e.Data)) return;
                if (each == null) last = e.Data;
                else if (IsHandleCreated) try { BeginInvoke(each, e.Data); } catch (InvalidOperationException) { }
            };
            process.OutputDataReceived += read;
            if (each != null) process.ErrorDataReceived += read;
            else process.ErrorDataReceived += delegate(object s, DataReceivedEventArgs e) { if (!string.IsNullOrEmpty(e.Data)) complaint = e.Data; };
            process.Exited += delegate
            {
                process.WaitForExit();
                if (each == null && last == "") done.TrySetException(new InvalidOperationException("The program gave no answer. " + complaint));
                else done.TrySetResult(last);
            };
            try
            {
                process.Start();
                job.Add(process);
                process.StandardInput.Close();
                process.BeginOutputReadLine();
                process.BeginErrorReadLine();
            }
            catch (Exception e) { done.TrySetException(e); }
            return done.Task;
        }

        protected override void OnFormClosed(FormClosedEventArgs e)
        {
            base.OnFormClosed(e);
            job.Dispose();
        }
    }
}
