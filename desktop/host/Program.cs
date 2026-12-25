using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace SystemFactory.Desktop
{
    internal static class Program
    {
        [STAThread]
        private static int Main(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Places places;
            try
            {
                places = new Places(AppDomain.CurrentDomain.BaseDirectory, args);
            }
            catch (Exception e)
            {
                MessageBox.Show(e.Message, "System Factory", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 2;
            }
            bool first;
            // every window of an installed copy holds this name: its files are not replaced while one is open
            using (var inUse = places.Portable ? null : new Mutex(false, "SystemFactoryProgram"))
            using (var mutex = new Mutex(true, places.InstanceName, out first))
            using (var raise = new EventWaitHandle(false, EventResetMode.AutoReset, places.InstanceName + ".show"))
            {
                if (!first)
                {
                    AllowSetForegroundWindow(AnyProcess);
                    raise.Set(); // the window that is already open comes to the front
                    return 0;
                }
                Application.Run(new MainWindow(places, raise));
                GC.KeepAlive(mutex);
                GC.KeepAlive(inUse);
            }
            return 0;
        }

        private const int AnyProcess = -1;

        [DllImport("user32.dll")]
        private static extern bool AllowSetForegroundWindow(int process);
    }

    /// <summary>Where the program, its settings and the person's data are. The program folder is never written to,
    /// except in the portable form, which keeps everything beside itself.</summary>
    internal sealed class Places
    {
        public const string Product = "System Factory";
        private const string InstalledInstance = "SystemFactoryDesktop";

        public readonly string App;
        public readonly bool Portable;
        public readonly string Home;
        private readonly string settingsFile;
        private readonly string givenData;

        public Places(string baseFolder, string[] args)
        {
            App = Path.GetFullPath(baseFolder).TrimEnd('\\');
            Portable = File.Exists(Path.Combine(App, "portable.txt"));
            Home = Portable ? App : Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "SystemFactory");
            settingsFile = Path.Combine(Home, "desktop.json");
            for (int i = 0; i < args.Length; i++)
            {
                if (args[i] != "--data" || i + 1 == args.Length)
                    throw new ArgumentException("Usage: \"System Factory.exe\" [--data FOLDER]");
                givenData = Path.GetFullPath(args[++i]);
            }
            if (!File.Exists(Python))
                throw new FileNotFoundException("The program folder is incomplete: " + Python + " is missing. " +
                                                "Install System Factory again. Your data is not affected.");
        }

        public string Python { get { return Path.Combine(App, "runtime", "python.exe"); } }
        public string Code { get { return Path.Combine(App, "app"); } }
        /// <summary>The folder came with the start (--data): nothing about it is stored.</summary>
        public bool Given { get { return givenData != null; } }
        public string WebViewData { get { return Path.Combine(givenData ?? Home, "webview"); } }
        public string DefaultData { get { return Path.Combine(Home, "data"); } }
        public string LogFile { get { return Path.Combine(DataFolder ?? DefaultData, "logs", "desktop.log"); } }

        public string InstanceName
        {
            get
            {
                if (!Portable && givenData == null) return InstalledInstance;
                using (var sha = SHA256.Create())
                {
                    byte[] hash = sha.ComputeHash(Encoding.UTF8.GetBytes((givenData ?? App).ToLowerInvariant()));
                    return InstalledInstance + "-" + BitConverter.ToString(hash, 0, 8).Replace("-", "");
                }
            }
        }

        /// <summary>The chosen data folder, or null before the first setup.</summary>
        public string DataFolder
        {
            get
            {
                return givenData ?? Stored("data");
            }
        }

        /// <summary>Basalt and its configuration, which start and stop with this window, or null.</summary>
        public string Basalt { get { return Given ? null : Stored("basalt"); } }
        public string BasaltConfig { get { return Given ? null : Stored("basalt_config"); } }

        private string Stored(string key)
        {
            if (!File.Exists(settingsFile)) return null;
            try
            {
                string value = Json.Text(Json.Read(File.ReadAllText(settingsFile, Encoding.UTF8)), key);
                // relative in the portable form, whose drive letter changes
                if (value == "") return null;
                if (value[0] == '\\' && !value.StartsWith("\\\\")) value = Path.GetPathRoot(Home).TrimEnd('\\') + value;
                return Path.GetFullPath(Path.Combine(Home, value));
            }
            catch (ArgumentException) { return null; } // unreadable: ask again, the data itself is untouched
        }

        private string Kept(string path)
        {
            string drive = Path.GetPathRoot(Home).TrimEnd('\\');
            if (!Portable) return path;
            if (path.StartsWith(Home + "\\", StringComparison.OrdinalIgnoreCase)) return path.Substring(Home.Length + 1);
            // beside the portable folder, on the same drive: kept without the letter
            return path.StartsWith(drive + "\\", StringComparison.OrdinalIgnoreCase) ? path.Substring(drive.Length) : path;
        }

        /// <summary>`basalt` and `basaltConfig` are both empty when Basalt is not to be started.</summary>
        public void Save(string folder, string basalt, string basaltConfig)
        {
            Directory.CreateDirectory(Home);
            string temporary = settingsFile + ".tmp";
            var kept = new Dictionary<string, object> { { "data", Kept(folder) } };
            if (basalt != "")
            {
                kept["basalt"] = Kept(basalt);
                kept["basalt_config"] = Kept(basaltConfig);
            }
            File.WriteAllText(temporary, Json.Write(kept), new UTF8Encoding(false));
            if (File.Exists(settingsFile)) File.Replace(temporary, settingsFile, null);
            else File.Move(temporary, settingsFile);
        }

        /// <summary>The full path of a chosen file, "" for none, or an explanation why it cannot be used.</summary>
        public static string AcceptFile(string choice, string extension, string what)
        {
            string path = choice.Trim().Trim('"');
            if (path == "") return "";
            path = Path.GetFullPath(path);
            if (!path.EndsWith(extension, StringComparison.OrdinalIgnoreCase) || !File.Exists(path))
                throw new ArgumentException(what + " must be an existing " + extension + " file:\n\n" + path);
            return path;
        }

        /// <summary>The folder that will really be used for a choice, or an explanation why it cannot be.</summary>
        public string Accept(string choice) { return Prepare(Resolve(choice)); }

        /// <summary>The folder that is meant. Makes nothing.</summary>
        public string Resolve(string choice)
        {
            string folder = Path.GetFullPath(choice.Trim()).TrimEnd('\\');
            if (folder.StartsWith("\\\\") || new DriveInfo(Path.GetPathRoot(folder)).DriveType == DriveType.Network) throw new ArgumentException("Choose a folder on this computer: the database does not work reliably on a network drive.");
            if (folder.EndsWith(":")) folder += "\\"; // a whole drive: a folder of its own is made below
            if (Directory.Exists(folder) && Directory.GetFileSystemEntries(folder).Length > 0
                && !File.Exists(Path.Combine(folder, "systemfactory.db")) && !File.Exists(Path.Combine(folder, "system-factory.json")))
                folder = Path.Combine(folder, Product); // do not spread files among somebody's own
            bool inProgram = (folder + "\\").StartsWith(App + "\\", StringComparison.OrdinalIgnoreCase);
            if (inProgram && !(Portable && !folder.Equals(App, StringComparison.OrdinalIgnoreCase)))
                throw new ArgumentException("Choose a folder outside the program folder: it is replaced by updates.");
            return folder;
        }

        /// <summary>Makes the folder and proves that it can be written to.</summary>
        public static string Prepare(string folder)
        {
            Directory.CreateDirectory(folder);
            string probe = Path.Combine(folder, ".write-test-" + Guid.NewGuid().ToString("N"));
            File.WriteAllText(probe, "");
            File.Delete(probe);
            return folder;
        }
    }
}
