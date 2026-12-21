using System;
using System.Linq;
using System.Reflection;
using System.Web.Script.Serialization;
using System.Windows.Forms;

[assembly: AssemblyTitle("Spicetify Updater")]
[assembly: AssemblyProduct("Spicetify Updater")]
[assembly: AssemblyVersion("3.1.0.0")]
[assembly: AssemblyFileVersion("3.1.0.0")]

namespace SpicetifyUpdater
{
    static class Program
    {
        internal static void PrintStatus(bool offline)
        {
            var status = Status.Local();
            if (!offline) status.Fetch();
            Console.WriteLine(new JavaScriptSerializer().Serialize(status));
        }

        [STAThread]
        static int Main(string[] args)
        {
            try
            {
                if (args.Length == 0)
                {
                    Application.EnableVisualStyles();
                    Application.SetCompatibleTextRenderingDefault(false);
                    Application.Run(new MainWindow());
                }
                else if (args.Contains("--status") && args.All(a => a == "--status" || a == "--offline"))
                    PrintStatus(args.Contains("--offline"));
                else if (args.Contains("--background") && args.All(a => a == "--background" || a == "--once"))
                    return Watcher.Run(args.Contains("--once"));
                else
                {
                    Console.WriteLine("SpicetifyUpdater.exe [--status [--offline] | --background [--once]]");
                    if (!args.Contains("--help")) return 2;
                }
                return 0;
            }
            catch (Exception ex)
            {
                if (args.Contains("--background")) Watcher.Log(ex.Message);
                else if (args.Length == 0) MessageBox.Show(ex.Message, "Spicetify Updater");
                else Console.Error.WriteLine(ex.Message);
                return 1;
            }
        }
    }
}
