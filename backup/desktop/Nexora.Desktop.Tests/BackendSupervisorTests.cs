using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;
using Xunit;
using Nexora.Desktop.Services;

namespace Nexora.Desktop.Tests;

public class BackendSupervisorTests
{
    private sealed class NoOpHttpMessageHandler : HttpMessageHandler
    {
        public bool Disposed { get; private set; }

        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
            => Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK));

        protected override void Dispose(bool disposing)
        {
            Disposed = true;
            base.Dispose(disposing);
        }
    }

    [Fact]
    public void ResolveBackendExecutable_HandlesEmptyRepoRoot()
    {
        var tempEmptyDir = Path.Combine(Path.GetTempPath(), "nexora_test_empty_" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(tempEmptyDir);
        try
        {
            var resolved = BackendSupervisor.ResolveBackendExecutable(tempEmptyDir);
            var localAppBinary = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "Nexora",
                "bin",
                "nexora-server.exe");

            if (File.Exists(localAppBinary))
            {
                Assert.Equal(localAppBinary, resolved);
            }
            else
            {
                var baseBinary = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "nexora-server.exe");
                var subBinary = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "server", "nexora-server.exe");
                if (!File.Exists(baseBinary) && !File.Exists(subBinary))
                {
                    Assert.Null(resolved);
                }
            }
        }
        finally
        {
            if (Directory.Exists(tempEmptyDir))
            {
                Directory.Delete(tempEmptyDir, true);
            }
        }
    }

    [Fact]
    public void ResolveBackendExecutable_FindsRepoDistServer_WhenPresent()
    {
        var tempRepo = Path.Combine(Path.GetTempPath(), "nexora_test_repo_" + Guid.NewGuid().ToString("N"));
        var serverDir = Path.Combine(tempRepo, "dist", "server");
        Directory.CreateDirectory(serverDir);
        var fakeServerExe = Path.Combine(serverDir, "nexora-server.exe");
        File.WriteAllText(fakeServerExe, "dummy");

        try
        {
            var resolved = BackendSupervisor.ResolveBackendExecutable(tempRepo);
            Assert.NotNull(resolved);
            Assert.True(File.Exists(resolved));
        }
        finally
        {
            if (Directory.Exists(tempRepo))
            {
                Directory.Delete(tempRepo, true);
            }
        }
    }

    [Fact]
    public async Task Dispose_DoesNotDisposeCallerInjectedHttpClient()
    {
        using var handler = new NoOpHttpMessageHandler();
        using var sharedHttp = new HttpClient(handler) { BaseAddress = new Uri("http://127.0.0.1:8000") };

        using (var supervisor = new BackendSupervisor(sharedHttp))
        {
            Assert.False(supervisor.IsManagedProcessRunning);
        }

        Assert.False(handler.Disposed);
        using var resp = await sharedHttp.GetAsync("/api/health");
        Assert.Equal(HttpStatusCode.OK, resp.StatusCode);
    }
}
