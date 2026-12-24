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
        private readonly TextBox folder = new TextBox();
        private readonly TableLayoutPanel list = new TableLayoutPanel();
        private readonly TextBox output = new TextBox();
        private readonly Button build = new Button(), check = new Button(), start = new Button();
        private readonly Job job = new Job(); // closing this window also ends a build that is under way

        public SetupWindow(Places places)
        {
            this.places = places;
            Text = "Set up System Factory";
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            Font = new Font("Segoe UI", 9.5F);
            ClientSize = new Size(MainWindow.Scaled(680), MainWindow.Scaled(560));
            MinimumSize = new Size(MainWindow.Scaled(560), MainWindow.Scaled(520));
            StartPosition = FormStartPosition.CenterParent;
            ShowInTaskbar = false;
            MaximizeBox = MinimizeBox = false;
            var page = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(20), ColumnCount = 1 };
            page.Controls.Add(Words("Data folder: workflows, repositories, settings and the database. Updates and uninstalling leave it alone."));
            page.Controls.Add(FolderRow());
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
            output.Visible = false;
            page.Controls.Add(output);
            page.Controls.Add(Words("Models and cloud providers are chosen later, on the Configuration page. Keys go into Windows Credential Manager."));
            page.Controls.Add(Buttons());
            foreach (Control c in page.Controls) page.RowStyles.Add(new RowStyle(c == output ? SizeType.Percent : SizeType.AutoSize, 100));
            Controls.Add(page);
            Shown += async delegate { await Check(); };
        }

        private static Label Words(string text)
        {
            return new Label { Text = text, AutoSize = true, MaximumSize = new Size(MainWindow.Scaled(620), 0), Margin = new Padding(3, 8, 3, 4) };
        }

        private Control FolderRow()
        {
            var row = new TableLayoutPanel { AutoSize = true, Dock = DockStyle.Fill, ColumnCount = 2 };
            row.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            row.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            folder.Text = places.DataFolder ?? places.DefaultData;
            folder.Dock = DockStyle.Fill;
            folder.ReadOnly = places.Given;
            folder.AccessibleName = "Data folder";
            var browse = new Button { Text = "Browse…", AutoSize = true, Enabled = !places.Given };
            browse.Click += delegate
            {
                using (var dialog = new FolderBrowserDialog { Description = "Data folder", SelectedPath = folder.Text })
                    if (dialog.ShowDialog(this) == DialogResult.OK) folder.Text = dialog.SelectedPath;
            };
            row.Controls.Add(folder);
            row.Controls.Add(browse);
            return row;
        }

        private Control Buttons()
        {
            var row = new FlowLayoutPanel { AutoSize = true, Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft };
            start.Text = places.DataFolder == null ? "Start" : "Save";
            build.Text = "Build sandbox image";
            check.Text = "Check again";
            var cancel = new Button { Text = "Cancel", DialogResult = DialogResult.Cancel };
            foreach (Button b in new[] { start, cancel, build, check }) { b.AutoSize = true; b.Padding = new Padding(8, 2, 8, 2); row.Controls.Add(b); }
            start.Enabled = build.Enabled = false;
            start.Click += delegate { Accept_(); };
            build.Click += async delegate { await Build(); };
            check.Click += async delegate { await Check(); };
            CancelButton = cancel;
            return row;
        }

        private void Accept_()
        {
            try
            {
                if (!places.Given) places.SaveDataFolder(places.Accept(folder.Text));
                DialogResult = DialogResult.OK;
            }
            catch (Exception e) // whatever is wrong with the folder, the person can choose another one
            {
                MessageBox.Show(this, e.Message, "This folder cannot be used", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
        }

        private async Task Check()
        {
            check.Enabled = start.Enabled = build.Enabled = false;
            list.Controls.Clear();
            list.Controls.Add(Words("Checking…"));
            string answer = "";
            string problem = null;
            try { answer = await Run("check", null); }
            catch (Exception e) { problem = e.Message; }
            if (IsDisposed) return;
            list.Controls.Clear();
            check.Enabled = true;
            bool usable = true, docker = false, image = false;
            try
            {
                if (problem != null) throw new InvalidOperationException(problem);
                foreach (object item in (object[])Json.Read(answer)["checks"])
                {
                    var found = (Dictionary<string, object>)item;
                    bool ok = (bool)found["ok"];
                    string id = Json.Text(found, "id");
                    if ((bool)found["required"] && !ok) usable = false;
                    if (id == "docker") docker = ok;
                    if (id == "sandbox") image = ok;
                    Row(id, found, ok);
                }
            }
            catch (Exception e)
            {
                usable = false;
                list.Controls.Add(Words("The check did not finish: " + e.Message));
            }
            start.Enabled = usable;
            build.Enabled = docker && !image;
        }

        private void Row(string id, Dictionary<string, object> found, bool ok)
        {
            list.Controls.Add(new Label
            {
                Text = (ok ? "✓ " : "✗ ") + Json.Text(found, "name") + (ok ? ": ready" : (bool)found["required"] ? ": missing" : ": optional"),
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
        }

        private async Task Build()
        {
            output.Clear();
            output.Visible = true;
            check.Enabled = start.Enabled = build.Enabled = false;
            try { await Run("build-image", delegate(string line) { output.AppendText(line + "\r\n"); }); }
            catch (Exception e) { output.AppendText(e.Message); }
            if (!IsDisposed) await Check();
        }

        /// <summary>Runs one action and returns its last line. `each` gets every line, on this window's thread.</summary>
        private Task<string> Run(string action, Action<string> each)
        {
            var done = new TaskCompletionSource<string>();
            var process = new Process { StartInfo = Backend.Command(places, action), EnableRaisingEvents = true };
            string last = "";
            DataReceivedEventHandler read = delegate(object s, DataReceivedEventArgs e)
            {
                if (string.IsNullOrEmpty(e.Data)) return;
                if (each == null) last = e.Data;
                else if (IsHandleCreated) try { BeginInvoke(each, e.Data); } catch (InvalidOperationException) { }
            };
            process.OutputDataReceived += read;
            if (each != null) process.ErrorDataReceived += read;
            process.Exited += delegate { process.WaitForExit(); done.TrySetResult(last); };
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
