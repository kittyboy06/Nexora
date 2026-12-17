using System;
using System.Threading;
using System.Threading.Tasks;

namespace Nexora.Desktop.Services;

/// <summary>
/// Manages a single cancellable background polling loop without duplicating CTS lifecycle boilerplate.
/// </summary>
public sealed class AsyncPollingController : IDisposable
{
    private readonly object _lock = new();
    private CancellationTokenSource? _cts;
    private Task? _pollTask;

    public bool IsRunning
    {
        get
        {
            lock (_lock)
            {
                return _pollTask is { IsCompleted: false };
            }
        }
    }

    /// <summary>
    /// Starts the polling loop if not already active. Continue polling while <paramref name="pollOnceAsync"/> returns true.
    /// </summary>
    public void StartIfNotRunning(Func<CancellationToken, Task<bool>> pollOnceAsync, TimeSpan interval)
    {
        ArgumentNullException.ThrowIfNull(pollOnceAsync);

        lock (_lock)
        {
            if (_pollTask is { IsCompleted: false })
            {
                return;
            }

            _cts?.Dispose();
            var cts = new CancellationTokenSource();
            _cts = cts;
            _pollTask = RunLoopAsync(pollOnceAsync, interval, cts.Token);
        }
    }

    public void Stop()
    {
        CancellationTokenSource? cts;
        lock (_lock)
        {
            cts = _cts;
            _cts = null;
            _pollTask = null;
        }

        if (cts == null)
        {
            return;
        }

        try
        {
            cts.Cancel();
        }
        catch (ObjectDisposedException)
        {
            // Already disposed
        }
        finally
        {
            cts.Dispose();
        }
    }

    private async Task RunLoopAsync(
        Func<CancellationToken, Task<bool>> pollOnceAsync,
        TimeSpan interval,
        CancellationToken token)
    {
        try
        {
            while (!token.IsCancellationRequested)
            {
                await Task.Delay(interval, token);
                if (token.IsCancellationRequested)
                {
                    break;
                }

                var shouldContinue = await pollOnceAsync(token);
                if (!shouldContinue)
                {
                    break;
                }
            }
        }
        catch (OperationCanceledException)
        {
            // Expected on stop/dispose
        }
    }

    public void Dispose()
    {
        Stop();
        GC.SuppressFinalize(this);
    }
}
