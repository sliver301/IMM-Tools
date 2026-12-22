using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;

// IMM Setup: unpacks the embedded payload (IMM.extension + install.ps1) to a
// temp folder, runs install.ps1 with the same arguments, then cleans up.
static class Program
{
    static int Main(string[] args)
    {
        string tmp = Path.Combine(Path.GetTempPath(), "IMM-Setup-" + Guid.NewGuid().ToString("N"));
        try
        {
            Directory.CreateDirectory(tmp);
            string zip = Path.Combine(tmp, "payload.zip");
            using (Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
            using (FileStream f = File.Create(zip))
                s.CopyTo(f);
            ZipFile.ExtractToDirectory(zip, tmp);
            File.Delete(zip);

            string script = Path.Combine(tmp, "install.ps1");
            var psi = new ProcessStartInfo("powershell.exe",
                "-NoProfile -ExecutionPolicy Bypass -File \"" + script + "\" " + string.Join(" ", args))
            { UseShellExecute = false };
            using (Process p = Process.Start(psi))
            {
                p.WaitForExit();
                return p.ExitCode;
            }
        }
        catch (Exception e)
        {
            Console.Error.WriteLine("IMM Setup failed: " + e.Message);
            Console.Error.WriteLine("Press Enter to close.");
            Console.ReadLine();
            return 1;
        }
        finally
        {
            try { Directory.Delete(tmp, true); } catch { }
        }
    }
}
