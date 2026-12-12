using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;

internal static class Launcher
{
    private const string BuildId = "__BUILD_ID__";

    [STAThread]
    private static int Main(string[] args)
    {
        try
        {
            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            string baseDir = Path.Combine(localAppData, "CCMediaConverter");
            string runtimeDir = Path.Combine(baseDir, "runtime-" + BuildId);
            string targetExe = Path.Combine(runtimeDir, "CCMediaConverter.exe");

            if (!File.Exists(targetExe))
            {
                ExtractRuntime(baseDir, runtimeDir, targetExe);
            }

            string selfPath = Assembly.GetExecutingAssembly().Location;
            string selfDir = Path.GetDirectoryName(selfPath) ?? "";

            var psi = new ProcessStartInfo
            {
                FileName = targetExe,
                Arguments = JoinArgs(args),
                UseShellExecute = false,
                WorkingDirectory = Environment.CurrentDirectory
            };
            psi.EnvironmentVariables["CC_LAUNCHER_DIR"] = selfDir;

            bool waitForExit = false;
            foreach (string a in args)
            {
                if (string.Equals(a, "--self-test", StringComparison.OrdinalIgnoreCase))
                {
                    waitForExit = true;
                    break;
                }
            }

            Process proc = Process.Start(psi);
            if (proc == null)
            {
                throw new InvalidOperationException("Failed to start CCMediaConverter runtime.");
            }

            if (waitForExit)
            {
                proc.WaitForExit();
                return proc.ExitCode;
            }
            return 0;
        }
        catch (Exception ex)
        {
            MessageBox.Show(
                "CC Media Converter failed to start:\n\n" + ex.Message,
                "CC Media Converter",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            return 1;
        }
    }

    private static void ExtractRuntime(string baseDir, string runtimeDir, string targetExe)
    {
        Directory.CreateDirectory(baseDir);

        using (var mutex = new Mutex(false, "Local\\CCMediaConverter_Extract_" + BuildId))
        {
            bool acquired = false;
            try
            {
                acquired = mutex.WaitOne(TimeSpan.FromSeconds(120));
            }
            catch (AbandonedMutexException)
            {
                acquired = true;
            }

            try
            {
                if (File.Exists(targetExe))
                {
                    return;
                }

                string tmpDir = Path.Combine(baseDir, "runtime-" + BuildId + ".tmp-" + Process.GetCurrentProcess().Id);
                if (Directory.Exists(tmpDir))
                {
                    Directory.Delete(tmpDir, true);
                }
                Directory.CreateDirectory(tmpDir);

                try
                {
                    using (Stream resStream = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
                    {
                        if (resStream == null)
                        {
                            throw new InvalidOperationException("Embedded runtime payload is missing.");
                        }
                        using (var archive = new ZipArchive(resStream, ZipArchiveMode.Read))
                        {
                            foreach (ZipArchiveEntry entry in archive.Entries)
                            {
                                string destPath = Path.GetFullPath(Path.Combine(tmpDir, entry.FullName));
                                if (!destPath.StartsWith(Path.GetFullPath(tmpDir) + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
                                {
                                    continue;
                                }
                                if (string.IsNullOrEmpty(entry.Name))
                                {
                                    Directory.CreateDirectory(destPath);
                                    continue;
                                }
                                string parent = Path.GetDirectoryName(destPath);
                                if (!string.IsNullOrEmpty(parent))
                                {
                                    Directory.CreateDirectory(parent);
                                }
                                entry.ExtractToFile(destPath, true);
                            }
                        }
                    }

                    if (Directory.Exists(runtimeDir))
                    {
                        Directory.Delete(runtimeDir, true);
                    }
                    Directory.Move(tmpDir, runtimeDir);
                }
                catch
                {
                    try { if (Directory.Exists(tmpDir)) Directory.Delete(tmpDir, true); } catch { }
                    throw;
                }

                // Best-effort cleanup of older cached runtime versions
                try
                {
                    foreach (string dir in Directory.GetDirectories(baseDir, "runtime-*"))
                    {
                        if (!string.Equals(Path.GetFullPath(dir), Path.GetFullPath(runtimeDir), StringComparison.OrdinalIgnoreCase))
                        {
                            try { Directory.Delete(dir, true); } catch { }
                        }
                    }
                }
                catch { }
            }
            finally
            {
                if (acquired)
                {
                    try { mutex.ReleaseMutex(); } catch { }
                }
            }
        }
    }

    private static string JoinArgs(string[] args)
    {
        if (args == null || args.Length == 0) return "";
        string[] quoted = new string[args.Length];
        for (int i = 0; i < args.Length; i++)
        {
            string a = args[i] ?? "";
            if (a.Length == 0 || a.IndexOfAny(new[] { ' ', '\t', '"' }) >= 0)
            {
                quoted[i] = "\"" + a.Replace("\"", "\\\"") + "\"";
            }
            else
            {
                quoted[i] = a;
            }
        }
        return string.Join(" ", quoted);
    }
}
