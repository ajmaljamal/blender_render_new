using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using UnityEngine;

public static class RunPython
{
    // Resolve a Python executable path. You can pass null to try best-guess defaults.
    public static string ResolvePython(string preferred = null)
    {
        if (!string.IsNullOrEmpty(preferred) && File.Exists(preferred)) return preferred;

        if (RuntimeInformation.IsOSPlatform(OSPlatform.Windows))
        {
            // Common names
            string[] candidates = { "python.exe", "python3.exe", @"C:\Windows\py.exe" };
            foreach (var c in candidates)
            {
                try
                {
                    var p = Which(c);
                    if (!string.IsNullOrEmpty(p)) return p;
                }
                catch { }
            }
        }
        else
        {
            // macOS/Linux
            string[] candidates = { "python3", "python" };
            foreach (var c in candidates)
            {
                try
                {
                    var p = Which(c);
                    if (!string.IsNullOrEmpty(p)) return p;
                }
                catch { }
            }
        }
        throw new FileNotFoundException("Python executable not found on PATH. Provide an explicit path or ship a runtime.");
    }

    // Cross‑platform "which"
    private static string Which(string tool)
    {
        var psi = new ProcessStartInfo
        {
            FileName = RuntimeInformation.IsOSPlatform(OSPlatform.Windows) ? "where" : "which",
            Arguments = tool,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false,
            CreateNoWindow = true
        };
        using var p = Process.Start(psi);
        p.WaitForExit();
        if (p.ExitCode == 0)
        {
            var line = p.StandardOutput.ReadLine();
            if (!string.IsNullOrEmpty(line) && File.Exists(line)) return line.Trim();
        }
        return null;
    }

    // Run a python script with args, capture stdout/stderr, with timeout & cancellation.
    public static async Task<(int exitCode, string stdout, string stderr)> ExecAsync(
        string pythonExe, string scriptPath, string args = "", string workingDir = null, int timeoutMs = 300000, CancellationToken ct = default)
    {
        if (string.IsNullOrEmpty(pythonExe)) pythonExe = ResolvePython();
        if (!File.Exists(scriptPath)) throw new FileNotFoundException("Script not found", scriptPath);

        var psi = new ProcessStartInfo
        {
            FileName = pythonExe,
            Arguments = Quote(scriptPath) + (string.IsNullOrWhiteSpace(args) ? "" : " " + args),
            WorkingDirectory = string.IsNullOrEmpty(workingDir) ? Path.GetDirectoryName(scriptPath) : workingDir,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false,
            CreateNoWindow = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8
        };

        using var p = new Process { StartInfo = psi, EnableRaisingEvents = true };

        var stdout = new StringBuilder();
        var stderr = new StringBuilder();

        var tcs = new TaskCompletionSource<int>();
        p.OutputDataReceived += (_, e) => { if (e.Data != null) stdout.AppendLine(e.Data); };
        p.ErrorDataReceived += (_, e) => { if (e.Data != null) stderr.AppendLine(e.Data); };
        p.Exited += (_, __) => tcs.TrySetResult(p.ExitCode);

        if (!p.Start()) throw new Exception("Failed to start python process.");

        p.BeginOutputReadLine();
        p.BeginErrorReadLine();

        using var timeoutCts = new CancellationTokenSource(timeoutMs);
        using var linked = CancellationTokenSource.CreateLinkedTokenSource(ct, timeoutCts.Token);

        try
        {
            await Task.Run(() => { linked.Token.WaitHandle.WaitOne(); }, CancellationToken.None);
            // if we got here via timeout/cancel, try to kill, otherwise fall through
            if (!tcs.Task.IsCompleted)
            {
                try { p.Kill(); } catch { }
                if (timeoutCts.IsCancellationRequested) throw new TimeoutException("Python process timed out.");
                if (ct.IsCancellationRequested) throw new OperationCanceledException(ct);
            }
        }
        catch (OperationCanceledException) { /* handled below */ }
        catch (TimeoutException) { /* handled below */ }
        finally
        {
            // Ensure exitCode result is set
            if (!tcs.Task.IsCompleted)
            {
                try { p.WaitForExit(2000); } catch { }
                tcs.TrySetResult(p.HasExited ? p.ExitCode : -1);
            }
        }

        var exit = await tcs.Task;
        return (exit, stdout.ToString().TrimEnd(), stderr.ToString().TrimEnd());
    }

    private static string Quote(string path) =>
        path.Contains(" ") ? $"\"{path}\"" : path;
}
