using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace SystemFactory.Desktop
{
    /// <summary>Short actions of the backend for one dialog. They end with it.</summary>
    internal sealed class Commands : IDisposable
    {
        private readonly Places places;
        private readonly Control owner;
        private readonly Job job = new Job();

        public Commands(Places places, Control owner)
        {
            this.places = places;
            this.owner = owner;
        }

        /// <summary>Runs one action and returns its last line. `each` gets every line, on the window's thread.</summary>
        public Task<string> Run(string action, Action<string> each, string data = null, Dictionary<string, string> extra = null)
        {
            var done = new TaskCompletionSource<string>();
            ProcessStartInfo command = Backend.Command(places, action, data);
            if (extra != null) foreach (var pair in extra) command.EnvironmentVariables[pair.Key] = pair.Value;
            var process = new Process { StartInfo = command, EnableRaisingEvents = true };
            string last = "", complaint = "";
            DataReceivedEventHandler read = delegate(object s, DataReceivedEventArgs e)
            {
                if (string.IsNullOrEmpty(e.Data)) return;
                if (each == null) last = e.Data;
                else if (owner.IsHandleCreated) try { owner.BeginInvoke(each, e.Data); } catch (InvalidOperationException) { }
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

        public void Dispose() { job.Dispose(); }
    }
}
