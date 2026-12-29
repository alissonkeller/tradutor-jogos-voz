using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class TradutorLauncher
{
    [STAThread]
    private static int Main(string[] args)
    {
        try
        {
            string baseDir = AppDomain.CurrentDomain.BaseDirectory;
            string pythonw = Path.Combine(baseDir, @".venv\Scripts\pythonw.exe");
            string mainPy = Path.Combine(baseDir, "main.py");

            if (!File.Exists(pythonw))
            {
                MessageBox.Show(
                    "Este é apenas o iniciador do código-fonte e precisa da pasta .venv (Python).\n\n" +
                    "Não encontrado:\n" + pythonw + "\n\n" +
                    "Para rodar SEM instalar Python, baixe o arquivo Tradutor-vX.Y.Z-windows.zip\n" +
                    "na aba Releases do GitHub (não use 'Code → Download ZIP').",
                    "Tradutor de Jogos",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return 1;
            }

            if (!File.Exists(mainPy))
            {
                MessageBox.Show(
                    "Arquivo principal não encontrado:\n" + mainPy,
                    "Tradutor de Jogos",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return 1;
            }

            string arguments = "\"" + mainPy + "\"";
            if (args != null && args.Length > 0)
            {
                for (int i = 0; i < args.Length; i++)
                {
                    arguments += " " + QuoteArg(args[i]);
                }
            }

            ProcessStartInfo psi = new ProcessStartInfo();
            psi.FileName = pythonw;
            psi.Arguments = arguments;
            psi.WorkingDirectory = baseDir;
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
            psi.WindowStyle = ProcessWindowStyle.Normal;

            Process.Start(psi);
            return 0;
        }
        catch (Exception ex)
        {
            MessageBox.Show(
                "Erro ao iniciar o Tradutor de Jogos:\n" + ex.Message,
                "Tradutor de Jogos",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            return 1;
        }
    }

    private static string QuoteArg(string arg)
    {
        if (string.IsNullOrEmpty(arg))
            return "\"\"";
        if (arg.IndexOfAny(new char[] { ' ', '\t', '"' }) < 0)
            return arg;
        return "\"" + arg.Replace("\"", "\\\"") + "\"";
    }
}
