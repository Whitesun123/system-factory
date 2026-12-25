using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

namespace SystemFactory.Desktop
{
    internal static class Json
    {
        public static Dictionary<string, object> Read(string text)
        {
            var found = new JavaScriptSerializer().DeserializeObject(text) as Dictionary<string, object>;
            if (found == null) throw new ArgumentException("not a JSON object");
            return found;
        }

        public static string Write(Dictionary<string, object> value) { return new JavaScriptSerializer().Serialize(value); }

        public static string Text(Dictionary<string, object> value, string key)
        {
            object found;
            return value.TryGetValue(key, out found) && found != null ? Convert.ToString(found) : "";
        }
    }

    /// <summary>A Windows job: when its last handle closes, also because this program crashed or was killed, Windows ends
    /// every process in it.</summary>
    internal sealed class Job : IDisposable
    {
        private const int ExtendedLimitInformation = 9;
        private const uint KillOnJobClose = 0x2000;
        private IntPtr handle;

        public Job()
        {
            handle = CreateJobObject(IntPtr.Zero, null);
            if (handle == IntPtr.Zero) throw new Win32Exception();
            var limits = new ExtendedLimits();
            limits.Basic.LimitFlags = KillOnJobClose;
            if (!SetInformationJobObject(handle, ExtendedLimitInformation, ref limits, (uint)Marshal.SizeOf(limits)))
                throw new Win32Exception();
        }

        public void Add(Process process)
        {
            if (!AssignProcessToJobObject(handle, process.Handle)) throw new Win32Exception();
        }

        public void Dispose()
        {
            IntPtr mine = Interlocked.Exchange(ref handle, IntPtr.Zero); // two threads may end it
            if (mine != IntPtr.Zero) CloseHandle(mine);
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct BasicLimits
        {
            public long PerProcessUserTimeLimit, PerJobUserTimeLimit;
            public uint LimitFlags;
            public UIntPtr MinimumWorkingSetSize, MaximumWorkingSetSize;
            public uint ActiveProcessLimit;
            public UIntPtr Affinity;
            public uint PriorityClass, SchedulingClass;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct ExtendedLimits
        {
            public BasicLimits Basic;
            public ulong ReadOperations, WriteOperations, OtherOperations, ReadBytes, WriteBytes, OtherBytes;
            public UIntPtr ProcessMemoryLimit, JobMemoryLimit, PeakProcessMemoryUsed, PeakJobMemoryUsed;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr CreateJobObject(IntPtr attributes, string name);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool SetInformationJobObject(IntPtr job, int type, ref ExtendedLimits info, uint length);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
        [DllImport("kernel32.dll")]
        private static extern bool CloseHandle(IntPtr handle);
    }

    /// <summary>The Python process. Its events are raised on other threads than the window's.</summary>
    internal sealed class Backend : IDisposable
    {
        // the server lets a running step finish for up to 30 seconds before it gives its workflow back to the queue
        private const int StopMilliseconds = 45000;
        private const int CleanMilliseconds = 45000;
        private const int ReportMilliseconds = 5000;
        private const int BriefMilliseconds = 4000;
        private const long LogBytes = 5 * 1024 * 1024;

        private readonly Places places;
        private readonly string logFile; // the data folder may be changed while this backend still ends
        private readonly Job job = new Job();
        private readonly object logLock = new object();
        private Process process;
        private volatile bool stopping;
        private readonly ManualResetEvent reported = new ManualResetEvent(false); // its end is in the log

        public event Action<string> Ready;
        public event Action<string, string> Failed; // kind, reason
        public event Action<string, string> Basalt; // state, detail

        public Backend(Places places)
        {
            this.places = places;
            logFile = places.LogFile;
        }

        /// <summary>A Python of this program, with a hidden console that its own children share.</summary>
        public static ProcessStartInfo Command(Places places, string action, string dataFolder = null)
        {
            var info = new ProcessStartInfo(places.Python, "-B -s -m systemfactory desktop " + action)
            {
                WorkingDirectory = places.Code, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
            };
            foreach (string name in new[] { "PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONINSPECT", "SF_BASALT", "SF_BASALT_CONFIG" })
                info.EnvironmentVariables.Remove(name);
            info.EnvironmentVariables["PYTHONUTF8"] = "1";
            if ((dataFolder ?? places.DataFolder) != null) info.EnvironmentVariables["SF_DATA_DIR"] = dataFolder ?? places.DataFolder;
            if (places.Basalt != null && places.BasaltConfig != null)
            {
                info.EnvironmentVariables["SF_BASALT"] = places.Basalt;
                info.EnvironmentVariables["SF_BASALT_CONFIG"] = places.BasaltConfig;
            }
            return info;
        }

        public void Start()
        {
            OpenLog();
            var process = new Process { StartInfo = Command(places, "serve"), EnableRaisingEvents = true };
            string[] failure = null;
            process.OutputDataReceived += delegate(object sender, DataReceivedEventArgs e)
            {
                if (string.IsNullOrEmpty(e.Data)) return;
                Dictionary<string, object> message;
                try { message = Json.Read(e.Data); }
                catch (ArgumentException) { Log(e.Data); return; }
                string kind = Json.Text(message, "event");
                Log(e.Data);
                if (kind == "ready" && Ready != null) Ready(Json.Text(message, "url"));
                if (kind == "basalt" && Basalt != null) Basalt(Json.Text(message, "state"), Json.Text(message, "detail"));
                if (kind == "failed") failure = new[] { Json.Text(message, "kind"), Json.Text(message, "reason") };
            };
            process.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e) { if (e.Data != null) Log(e.Data); };
            process.Exited += delegate
            {
                process.WaitForExit(); // until its last lines were read
                Log("backend ended with code " + process.ExitCode);
                reported.Set();
                if (stopping) return;
                job.Dispose(); // Basalt must not go on without anybody who watches it
                if (Failed == null) return;
                if (failure != null) Failed(failure[0], failure[1]);
                else Failed("ended", "The backend ended unexpectedly (code " + process.ExitCode + ").");
            };
            process.Start();
            this.process = process; // only a process that really began can be stopped
            job.Add(process);
            process.BeginOutputReadLine();
            process.BeginErrorReadLine();
            Send("start\n"); // only now: whatever it starts belongs to the job too
        }

        /// <summary>Another try after Basalt failed.</summary>
        public void StartBasalt()
        {
            try { Send("basalt\n"); }
            catch (IOException) { } // the backend ended in this moment, and says so itself
        }

        private void Send(string line)
        {
            // not through StandardInput, which may put a byte order mark before the first line
            byte[] bytes = Encoding.ASCII.GetBytes(line);
            process.StandardInput.BaseStream.Write(bytes, 0, bytes.Length);
            process.StandardInput.BaseStream.Flush();
        }

        /// <summary>Asks the backend to end; ends it if it does not; then removes what it could not remove itself.</summary>
        public Task Stop()
        {
            stopping = true;
            return Task.Run(delegate
            {
                bool ended = process == null || process.HasExited;
                if (!ended)
                {
                    try { process.StandardInput.BaseStream.Close(); }
                    catch (IOException) { } // it ended in this moment
                    ended = process.WaitForExit(StopMilliseconds) && process.ExitCode == 0;
                }
                else if (process != null) ended = process.ExitCode == 0;
                job.Dispose();
                if (process != null) reported.WaitOne(ReportMilliseconds);
                if (!ended) Clean();
            });
        }

        /// <summary>Windows is ending the session and gives a program only a few seconds.</summary>
        public void StopBriefly()
        {
            stopping = true;
            if (process == null || process.HasExited) return;
            try { process.StandardInput.BaseStream.Close(); }
            catch (IOException) { }
            process.WaitForExit(BriefMilliseconds);
        }

        private void Clean()
        {
            Log("the backend was ended; removing its containers");
            using (var cleaner = Process.Start(Command(places, "clean")))
            {
                cleaner.StandardInput.Close();
                cleaner.BeginOutputReadLine();
                cleaner.BeginErrorReadLine();
                if (!cleaner.WaitForExit(CleanMilliseconds)) cleaner.Kill(); // the next start removes them
            }
        }

        private void OpenLog()
        {
            Directory.CreateDirectory(Path.GetDirectoryName(logFile));
            var file = new FileInfo(logFile);
            if (!file.Exists || file.Length < LogBytes) return;
            File.Copy(logFile, logFile + ".1", true);
            File.Delete(logFile);
        }

        private void Log(string line)
        {
            lock (logLock)
            {
                try { File.AppendAllText(logFile, DateTime.UtcNow.ToString("yyyy-MM-dd HH:mm:ss'Z' ") + line + "\r\n"); }
                catch (IOException) { } // a log that is open elsewhere must not stop the program
                catch (UnauthorizedAccessException) { }
            }
        }

        public void Dispose()
        {
            stopping = true;
            job.Dispose(); // the process object stays for its Exited handler, which runs on another thread
        }
    }
}
