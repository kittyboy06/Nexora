using System;
using System.Diagnostics;
using System.IO;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;

namespace Nexora.Desktop.Services;

public class BackendSupervisor : IBackendSupervisor
{
    private readonly HttpClient _httpClient;
    private readonly bool _ownsHttpClient;
    private readonly object _lock = new();
    private readonly Win32JobObject _jobObject = new();
    private Process? _backendProcess;

    public bool IsManagedProcessRunning
    {
        get
        {
            lock (_lock)
            {
                try
                {
                    return _backendProcess is { HasExited: false };
                }
                catch (Exception ex) when (ex is InvalidOperationException or ObjectDisposedException)
                {
                    return false;
                }
            }
        }
    }

    public int? ProcessId
    {
        get
        {
            lock (_lock)
            {
                try
                {
                    return _backendProcess is { HasExited: false } proc ? proc.Id : null;
                }
                catch (Exception ex) when (ex is InvalidOperationException or ObjectDisposedException)
                {
                    return null;
                }
            }
        }
    }

    public BackendSupervisor(HttpClient? httpClient = null)
    {
        _ownsHttpClient = httpClient == null;
        _httpClient = httpClient ?? new HttpClient { Timeout = TimeSpan.FromSeconds(2) };
    }

    public async Task<bool> EnsureBackendRunningAsync(string repoRoot, CancellationToken cancellationToken = default)
    {
        if (await ProbeHealthAsync(cancellationToken))
        {
            return true;
        }

        var localAppBinary = EmbeddedBackendExtractor.GetLocalAppBinaryPath();
        await EmbeddedBackendExtractor.ExtractIfPresentAsync(localAppBinary, cancellationToken);

        lock (_lock)
        {
            StopManagedProcessLocked();

            var serverExe = ResolveBackendExecutable(repoRoot, extractEmbedded: false);
            var startInfo = BuildStartInfo(repoRoot, serverExe);

            try
            {
                _backendProcess = Process.Start(startInfo)
                    ?? throw new InvalidOperationException("Backend process did not start.");

                _jobObject.BindProcess(_backendProcess.Handle);
                _ = DrainStreamAsync(_backendProcess.StandardOutput);
                _ = DrainStreamAsync(_backendProcess.StandardError);
            }
            catch (Exception ex)
            {
                throw new InvalidOperationException($"Failed to launch backend process: {ex.Message}", ex);
            }
        }

        var timeout = DateTime.UtcNow.AddSeconds(10);
        while (DateTime.UtcNow < timeout && !cancellationToken.IsCancellationRequested)
        {
            if (await ProbeHealthAsync(cancellationToken))
            {
                return true;
            }

            await Task.Delay(250, cancellationToken);
        }

        return false;
    }

    private static ProcessStartInfo BuildStartInfo(string repoRoot, string? serverExe)
    {
        var hasBundledExe = !string.IsNullOrEmpty(serverExe);
        return new ProcessStartInfo
        {
            FileName = hasBundledExe ? serverExe! : "python",
            Arguments = hasBundledExe
                ? "--host 127.0.0.1 --port 8000"
                : "-m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000",
            WorkingDirectory = hasBundledExe ? (Path.GetDirectoryName(serverExe) ?? repoRoot) : repoRoot,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
        };
    }

    private static async Task DrainStreamAsync(StreamReader stream)
    {
        try
        {
            while (await stream.ReadLineAsync() != null)
            {
                // Keep redirected pipes from blocking the backend process.
            }
        }
        catch (Exception ex) when (ex is ObjectDisposedException or IOException)
        {
            // Expected when stopping or exiting.
        }
    }

    private async Task<bool> ProbeHealthAsync(CancellationToken cancellationToken)
    {
        try
        {
            using var response = await _httpClient.GetAsync("http://127.0.0.1:8000/api/health", cancellationToken);
            return response.IsSuccessStatusCode;
        }
        catch
        {
            return false;
        }
    }

    public void StopBackend()
    {
        lock (_lock)
        {
            StopManagedProcessLocked();
            _jobObject.Dispose();
        }
    }

    private void StopManagedProcessLocked()
    {
        if (_backendProcess == null)
        {
            return;
        }

        try
        {
            if (!_backendProcess.HasExited)
            {
                _backendProcess.Kill(entireProcessTree: true);
                _backendProcess.WaitForExit(3000);
            }
        }
        catch
        {
            // Ignore shutdown errors
        }
        finally
        {
            _backendProcess.Dispose();
            _backendProcess = null;
        }
    }

    public void Dispose()
    {
        StopBackend();
        if (_ownsHttpClient)
        {
            _httpClient.Dispose();
        }
        GC.SuppressFinalize(this);
    }

    public static string? ResolveBackendExecutable(string repoRoot)
        => ResolveBackendExecutable(repoRoot, extractEmbedded: true);

    private static string? ResolveBackendExecutable(string repoRoot, bool extractEmbedded)
    {
        var localAppBinary = EmbeddedBackendExtractor.GetLocalAppBinaryPath();
        if (extractEmbedded)
        {
            EmbeddedBackendExtractor.ExtractIfPresent(localAppBinary);
        }

        if (File.Exists(localAppBinary))
        {
            return localAppBinary;
        }

        var baseDir = AppDomain.CurrentDomain.BaseDirectory;
        var directBinary = Path.Combine(baseDir, EmbeddedBackendExtractor.ServerExecutableName);
        if (File.Exists(directBinary))
        {
            return directBinary;
        }

        var subDirBinary = Path.Combine(baseDir, "server", EmbeddedBackendExtractor.ServerExecutableName);
        if (File.Exists(subDirBinary))
        {
            return subDirBinary;
        }

        if (!string.IsNullOrEmpty(repoRoot))
        {
            var repoBinary = Path.Combine(repoRoot, "dist", "server", EmbeddedBackendExtractor.ServerExecutableName);
            if (File.Exists(repoBinary))
            {
                return repoBinary;
            }
        }

        return null;
    }
}
