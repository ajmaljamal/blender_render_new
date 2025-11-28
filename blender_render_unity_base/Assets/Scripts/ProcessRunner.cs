using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using UnityEngine;

public static class ProcessRunner
{
    // Minimal cross‑platform quoting for args
    private static string Q(string s) => s.Contains(" ") ? $"\"{s}\"" : s;

    /// Run a process with arguments & environment, capture stdout/stderr.
    public static async Task<(int exitCode, string stdout, string stderr)> RunAsync(
        string exePath,
        IEnumerable<string> args,
        Dictionary<string, string> env = null,
        string workingDir = null,
        int timeoutMs = 300_000 // 5 min default
    )
    {
        if (string.IsNullOrEmpty(exePath) || !File.Exists(exePath))
            throw new FileNotFoundException("Executable not found", exePath);

        var psi = new ProcessStartInfo
        {
            FileName = exePath,
            Arguments = string.Join(" ", System.Linq.Enumerable.Select(args, Q)),
            UseShellExecute = false,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            CreateNoWindow = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
            WorkingDirectory = string.IsNullOrEmpty(workingDir) ? Path.GetDirectoryName(exePath) : workingDir
        };

        if (env != null)
        {
            foreach (var kv in env)
            {
                // Overwrite or add
                if (psi.EnvironmentVariables.ContainsKey(kv.Key))
                    psi.EnvironmentVariables[kv.Key] = kv.Value ?? "";
                else
                    psi.EnvironmentVariables.Add(kv.Key, kv.Value ?? "");
            }
        }

        var p = new Process { StartInfo = psi, EnableRaisingEvents = true };

        var sbOut = new StringBuilder();
        var sbErr = new StringBuilder();
        var tcs = new TaskCompletionSource<int>();

        p.OutputDataReceived += (_, e) => { if (e.Data != null) sbOut.AppendLine(e.Data); };
        p.ErrorDataReceived += (_, e) => { if (e.Data != null) sbErr.AppendLine(e.Data); };
        p.Exited += (_, __) => tcs.TrySetResult(p.ExitCode);

        if (!p.Start())
            throw new Exception("Failed to start process: " + exePath);

        p.BeginOutputReadLine();
        p.BeginErrorReadLine();

        using (var cts = new System.Threading.CancellationTokenSource(timeoutMs))
        {
            var finished = await Task.WhenAny(tcs.Task, Task.Delay(timeoutMs, cts.Token));
            if (finished != tcs.Task)
            {
                try { p.Kill(); } catch { }
                throw new TimeoutException($"Process timed out after {timeoutMs} ms");
            }
        }

        var exit = await tcs.Task;
        return (exit, sbOut.ToString().TrimEnd(), sbErr.ToString().TrimEnd());
    }
}
