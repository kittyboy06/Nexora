using System;
using System.IO;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;

namespace Nexora.Desktop.Services;

/// <summary>
/// Locates and extracts a bundled backend executable from assembly manifest resources when present.
/// </summary>
internal static class EmbeddedBackendExtractor
{
    public const string ServerExecutableName = "nexora-server.exe";

    public static string GetLocalAppBinaryPath()
    {
        var localAppDir = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "Nexora",
            "bin");
        return Path.Combine(localAppDir, ServerExecutableName);
    }

    public static void ExtractIfPresent(string targetPath)
    {
        try
        {
            using var stream = OpenEmbeddedResourceStream();
            if (stream == null || !NeedsExtraction(targetPath, stream.Length))
            {
                return;
            }

            EnsureParentDirectory(targetPath);
            using var fs = new FileStream(targetPath, FileMode.Create, FileAccess.Write, FileShare.None);
            stream.CopyTo(fs);
        }
        catch
        {
            // Non-fatal if embedded resource is missing or extraction fails in dev mode
        }
    }

    public static async Task ExtractIfPresentAsync(string targetPath, CancellationToken cancellationToken = default)
    {
        try
        {
            await using var stream = OpenEmbeddedResourceStream();
            if (stream == null || !NeedsExtraction(targetPath, stream.Length))
            {
                return;
            }

            EnsureParentDirectory(targetPath);
            await using var fs = new FileStream(
                targetPath,
                FileMode.Create,
                FileAccess.Write,
                FileShare.None,
                bufferSize: 81920,
                useAsync: true);
            await stream.CopyToAsync(fs, cancellationToken);
        }
        catch (OperationCanceledException)
        {
            throw;
        }
        catch
        {
            // Non-fatal if embedded resource is missing or extraction fails in dev mode
        }
    }

    private static Stream? OpenEmbeddedResourceStream()
    {
        var assemblies = new[]
        {
            Assembly.GetEntryAssembly(),
            typeof(EmbeddedBackendExtractor).Assembly,
            Assembly.GetExecutingAssembly(),
        };

        foreach (var asm in assemblies)
        {
            if (asm == null)
            {
                continue;
            }

            var resNames = asm.GetManifestResourceNames();
            var match = Array.Find(
                resNames,
                r => r.Equals(ServerExecutableName, StringComparison.OrdinalIgnoreCase)
                    || r.EndsWith($".{ServerExecutableName}", StringComparison.OrdinalIgnoreCase)
                    || r.EndsWith(ServerExecutableName, StringComparison.OrdinalIgnoreCase));

            if (match == null)
            {
                continue;
            }

            var stream = asm.GetManifestResourceStream(match);
            if (stream != null)
            {
                return stream;
            }
        }

        return null;
    }

    private static bool NeedsExtraction(string targetPath, long expectedLength)
        => !File.Exists(targetPath) || new FileInfo(targetPath).Length != expectedLength;

    private static void EnsureParentDirectory(string targetPath)
    {
        var targetDir = Path.GetDirectoryName(targetPath);
        if (!string.IsNullOrEmpty(targetDir) && !Directory.Exists(targetDir))
        {
            Directory.CreateDirectory(targetDir);
        }
    }
}
