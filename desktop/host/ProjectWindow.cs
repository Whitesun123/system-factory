using System;
using System.Collections.Generic;
using System.Drawing;
using System.Linq;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace SystemFactory.Desktop
{
    /// <summary>Adds a folder of the person as a project, or updates the copy that was made of it. Only this window names a
    /// folder: the page can ask for it to be opened, and nothing else.</summary>
    internal sealed class ProjectWindow : Form
    {
        private const int Shown_ = 8; // names in one list; the rest is counted

        private readonly Commands commands;
        private readonly string known; // the project to update, or null
        private readonly TextBox folder = new TextBox { ReadOnly = true }, name = new TextBox();
        private readonly Label report = new Label();
        private readonly Button browse = new Button { Text = "Choose folder…", AccessibleName = "Choose the folder of the project" };
        private readonly Button accept = new Button { Text = "Add", Enabled = false };
        private readonly Button remove = new Button { Text = "Remove from the list", Visible = false };
        private readonly Button cancel = new Button { Text = "Cancel", DialogResult = DialogResult.Cancel };
        private bool working;
        private bool named;     // it was added before and keeps its name
        private bool looked;    // the report shows what would be copied
        private string seen = ""; // and names it, so that nothing else is copied
        private readonly List<Label> texts = new List<Label>();

        /// <summary>What the page should select now, "" for nothing, or null when nothing changed.</summary>
        public string Result { get; private set; }

        /// <summary>It was closed while tests ran. With Docker their container is still there.</summary>
        public bool Interrupted { get; private set; }

        public ProjectWindow(Places places, string known)
        {
            this.known = known;
            commands = new Commands(places, this);
            Text = known == null ? "Add a project" : "Update project " + known;
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            Font = new Font("Segoe UI", 9.5F);
            Rectangle screen = Screen.FromPoint(Cursor.Position).WorkingArea;
            ClientSize = new Size(Math.Min(MainWindow.Scaled(640), screen.Width - MainWindow.Scaled(40)),
                                  Math.Min(MainWindow.Scaled(560), screen.Height - MainWindow.Scaled(60)));
            MinimumSize = new Size(MainWindow.Scaled(460), MainWindow.Scaled(320));
            StartPosition = FormStartPosition.CenterParent;
            ShowInTaskbar = MaximizeBox = MinimizeBox = false;
            var page = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(20, 16, 20, 4), ColumnCount = 1, AutoScroll = true };
            page.Controls.Add(Words("System Factory makes a copy of your project's folder and works only on that copy. Your folder is never changed. " +
                                    "The project must be written in Python and need no other packages than pytest."));
            page.Controls.Add(Row("Folder", folder, browse));
            page.Controls.Add(Row("Name", name, null));
            report.Text = "Choose the folder first. Nothing is copied before you press Add.";
            report.AutoSize = true;
            report.Margin = new Padding(3, 12, 3, 8);
            report.UseMnemonic = false; // names of files may hold an ampersand
            texts.Add(report);
            page.Controls.Add(report);
            page.Controls.Add(Words("The project's own tests then run once, locked in by the protection you chose in Setup. If you work with cloud models, " +
                                    "they receive code of this project."));
            foreach (Control c in page.Controls) page.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            Controls.Add(page);
            Controls.Add(Buttons());
            page.ClientSizeChanged += delegate { Fit(page); };
            Fit(page);
            browse.Click += async delegate { await Choose(); };
            name.Enabled = false;
            if (known != null) { name.Text = known; remove.Visible = true; accept.Text = "Update"; } // it can be removed even if the folder is gone
            Shown += async delegate { if (known != null) await Look(); };
        }

        private void Fit(Control page)
        {
            int width = Math.Max(MainWindow.Scaled(200), page.ClientSize.Width - page.Padding.Horizontal - MainWindow.Scaled(30));
            foreach (Label text in texts) text.MaximumSize = new Size(width, 0);
        }

        private Label Words(string text)
        {
            var label = new Label { Text = text, AutoSize = true, Margin = new Padding(3, 6, 3, 6) };
            texts.Add(label);
            return label;
        }

        private static Control Row(string text, TextBox box, Button button)
        {
            var row = new TableLayoutPanel { AutoSize = true, Dock = DockStyle.Fill, ColumnCount = 3 };
            row.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, MainWindow.Scaled(80)));
            row.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            row.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            box.Dock = DockStyle.Fill;
            box.AccessibleName = text;
            row.Controls.Add(new Label { Text = text, AutoSize = true, Anchor = AnchorStyles.Left });
            row.Controls.Add(box);
            if (button != null) { button.AutoSize = true; row.Controls.Add(button); }
            return row;
        }

        private Control Buttons()
        {
            var row = new FlowLayoutPanel { AutoSize = true, Dock = DockStyle.Bottom, Padding = new Padding(16, 4, 16, 12), FlowDirection = FlowDirection.RightToLeft };
            foreach (Button b in new[] { accept, cancel, remove }) { b.AutoSize = true; b.Padding = new Padding(8, 2, 8, 2); row.Controls.Add(b); }
            accept.Click += async delegate { await Add(); };
            remove.Click += async delegate { await Remove(); };
            AcceptButton = accept;
            CancelButton = cancel;
            return row;
        }

        private async Task Choose()
        {
            using (var dialog = new FolderBrowserDialog { Description = "The folder of your Python project", SelectedPath = folder.Text, ShowNewFolderButton = false })
            {
                if (dialog.ShowDialog(this) != DialogResult.OK) return;
                folder.Text = dialog.SelectedPath;
            }
            name.Text = "";
            remove.Visible = false;
            await Look();
        }

        /// <summary>Shows what would be copied.</summary>
        private async Task Look()
        {
            looked = false;
            Dictionary<string, object> found = await Ask("project-look", "Looking at the folder…");
            if (found == null || Json.Text(found, "problem") != "") return;
            bool update = (bool)found["known"];
            folder.Text = Json.Text(found, "folder");
            name.Text = Json.Text(found, "id");
            seen = Json.Text(found, "seen");
            accept.Text = update ? "Update" : "Add";
            remove.Visible = update;
            named = (bool)found["named"];
            looked = true;
            Work(false);
            string text = found["files"] + (Convert.ToInt32(found["files"]) == 1 ? " file" : " files") + " would be copied.";
            text += Listed("Left out:", found["left_out"], "\nAlso left out: whatever a .gitignore file names.");
            text += Listed("These would be copied, but seem to hold a key or a password. Look at them first:", found["suspicious"], "");
            report.Text = text;
            accept.Focus();
        }

        private static string Listed(string title, object items, string end)
        {
            var all = ((object[])items).Select(x => "   " + x).ToArray();
            if (all.Length == 0) return end;
            return "\n\n" + title + "\n" + string.Join("\n", all.Take(Shown_)) + (all.Length > Shown_ ? "\n   and " + (all.Length - Shown_) + " more" : "") + end;
        }

        private async Task Add()
        {
            bool update = accept.Text == "Update";
            Dictionary<string, object> found = await Ask("project-add", "Copying the folder and running its tests. This can take a minute…");
            if (found == null) return;
            if (Json.Text(found, "problem") != "")
            {
                if (!(bool)found["changed"]) return;
                await Look();
                if (looked) report.Text = "The files in the folder have changed. Please look again:\n\n" + report.Text;
                return;
            }
            Result = Json.Text(found, "id");
            int tests = Convert.ToInt32(found["tests"]);
            MessageBox.Show(this, (update ? "Updated: " : "Added: ") + Result + ".\n\n" +
                            (tests == 1 ? "Its test passes." : tests > 1 ? "Its " + tests + " tests pass." : "It has no tests yet, so only your example and the reviewers' checks guard a change. Read each change with care.") +
                            "\n\nNow describe what should be done. Workflows started from now on use this copy.",
                            Text, MessageBoxButtons.OK, MessageBoxIcon.Information);
            DialogResult = DialogResult.OK;
        }

        private async Task Remove()
        {
            if (MessageBox.Show(this, "Remove " + name.Text + " from the list?\n\nYour folder, the copy and earlier workflows stay.", Text,
                                MessageBoxButtons.YesNo, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) != DialogResult.Yes) return;
            Dictionary<string, object> found = await Ask("project-remove", "Removing…");
            if (found == null || Json.Text(found, "problem") != "") return;
            Result = "";
            DialogResult = DialogResult.OK;
        }

        /// <summary>The answer. A problem in it was shown. Null when there is none, or when the window is gone.</summary>
        private async Task<Dictionary<string, object>> Ask(string action, string meanwhile)
        {
            string problem;
            Dictionary<string, object> answer = null;
            Work(true);
            report.Text = meanwhile;
            try
            {
                answer = Json.Read(await commands.Run(action, null, null, new Dictionary<string, string>
                {
                    { "SF_PROJECT_FOLDER", folder.Text }, { "SF_PROJECT_NAME", name.Text }, { "SF_PROJECT_SEEN", seen }
                }));
                problem = Json.Text(answer, "problem");
            }
            catch (Exception e) { problem = e.Message; }
            if (IsDisposed) return null;
            Work(false);
            if (problem != "") report.Text = problem;
            return answer;
        }

        private void Work(bool on)
        {
            UseWaitCursor = working = on;
            browse.Enabled = !on && known == null;
            accept.Enabled = !on && looked;
            remove.Enabled = !on && remove.Visible;
            name.Enabled = !on && looked && !named;
        }

        protected override void OnFormClosed(FormClosedEventArgs e)
        {
            base.OnFormClosed(e);
            Interrupted = working;
            commands.Dispose();
        }
    }
}
