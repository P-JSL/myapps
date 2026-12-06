using System;
using System.Diagnostics;
using System.IO;
using System.Threading;

internal static class WindowsHostLauncher
{
    private static void Copy(Stream source, Stream target)
    {
        byte[] buffer = new byte[8192];
        int count;
        while ((count = source.Read(buffer, 0, buffer.Length)) != 0)
        {
            target.Write(buffer, 0, count);
            target.Flush();
        }
    }

    private static void ForwardInput(Process host)
    {
        try
        {
            using (Stream input = host.StandardInput.BaseStream)
                Copy(Console.OpenStandardInput(), input);
        }
        catch (IOException) { }
    }

    private static int Main()
    {
        string directory = AppDomain.CurrentDomain.BaseDirectory;
        var start = new ProcessStartInfo
        {
            FileName = Path.Combine(directory, "runtime", "python.exe"),
            Arguments = "-I -B \"" + Path.Combine(directory, "antivirus_host.py") + "\"",
            WorkingDirectory = directory,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardInput = true,
            RedirectStandardOutput = true
        };
        using (Process host = Process.Start(start))
        {
            var input = new Thread(() => ForwardInput(host)) { IsBackground = true };
            input.Start();
            try
            {
                Copy(host.StandardOutput.BaseStream, Console.OpenStandardOutput());
                host.WaitForExit();
                return host.ExitCode;
            }
            catch (IOException)
            {
                if (!host.HasExited) host.Kill();
                return 1;
            }
        }
    }
}
