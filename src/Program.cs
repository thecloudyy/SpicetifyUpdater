using System;
using System.Linq;
using System.Reflection;
using System.Web.Script.Serialization;
using System.Windows.Forms;

[assembly: AssemblyTitle("Spicetify Updater")]
[assembly: AssemblyProduct("Spicetify Updater")]
[assembly: AssemblyVersion("3.2.0.0")]
[assembly: AssemblyFileVersion("3.2.0.0")]

namespace SpicetifyUpdater
{
    static class Program
    {
        internal static readonly string AppVersion = FormatVersion();

        static string FormatVersion()
        {
            Version v = Assembly.GetExecutingAssembly().GetName().Version;
            return v != null ? v.Major + "." + v.Minor + "." + v.Build : "3.2.0";
        }

        internal static void PrintStatus(bool offline)
        {
            var status = Status.Local();
            if (!offline) status.Fetch();
            Console.WriteLine(new JavaScriptSerializer().Serialize(status));
        }

        [STAThread]
        static int Main(string[] args)
        {
            bool background = args.Contains("--background");
            AppDomain.CurrentDomain.UnhandledException += (sender, e) => {
                var ex = e.ExceptionObject as Exception;
                string message = ex != null ? ex.Message : Convert.ToString(e.ExceptionObject);
                if (background) Watcher.Log("Unhandled error: " + message);
                else if (args.Length == 0) MessageBox.Show(message, "Spicetify Updater", MessageBoxButtons.OK, MessageBoxIcon.Error);
                else Console.Error.WriteLine(message);
            };
            try
            {
                if (args.Length == 0)
                {
                    Application.EnableVisualStyles();
                    Application.SetCompatibleTextRenderingDefault(false);
                    Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
                    Application.ThreadException += (sender, e) =>
                        MessageBox.Show(e.Exception.Message, "Spicetify Updater", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    Application.Run(new MainWindow());
                }
                else if (args.Contains("--status") && args.All(a => a == "--status" || a == "--offline"))
                    PrintStatus(args.Contains("--offline"));
                else if (background && args.All(a => a == "--background" || a == "--once"))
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
                if (background) Watcher.Log(ex.Message);
                else if (args.Length == 0) MessageBox.Show(ex.Message, "Spicetify Updater", MessageBoxButtons.OK, MessageBoxIcon.Error);
                else Console.Error.WriteLine(ex.Message);
                return 1;
            }
        }
    }
}
