using System;
using System.Threading.Tasks;
using CommunityToolkit.Mvvm.ComponentModel;

namespace Nexora.Desktop.ViewModels;

/// <summary>
/// Shared observable base providing busy state, status/error reporting, and uniform async execution guards.
/// </summary>
public abstract partial class ViewModelBase : ObservableObject
{
    [ObservableProperty]
    private bool _isLoading;

    [ObservableProperty]
    private string _statusMessage = string.Empty;

    [ObservableProperty]
    private string? _errorMessage;

    protected async Task RunBusyAsync(
        string? busyMessage,
        Func<Task> action,
        Func<Exception, string>? errorFormatter = null,
        bool clearError = true,
        bool propagateToStatus = true)
    {
        ArgumentNullException.ThrowIfNull(action);

        IsLoading = true;
        if (clearError)
        {
            ErrorMessage = null;
        }
        if (busyMessage != null)
        {
            StatusMessage = busyMessage;
        }

        try
        {
            await action();
        }
        catch (OperationCanceledException)
        {
            // Ignore cooperative cancellations
        }
        catch (Exception ex)
        {
            var formatted = errorFormatter != null ? errorFormatter(ex) : ex.Message;
            ErrorMessage = formatted;
            if (propagateToStatus)
            {
                StatusMessage = formatted;
            }
        }
        finally
        {
            IsLoading = false;
        }
    }
}
