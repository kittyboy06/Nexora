using System;
using System.Collections.ObjectModel;
using System.Threading.Tasks;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Nexora.Desktop.Services;

namespace Nexora.Desktop.ViewModels;

/// <summary>
/// Manages backend health status, active model selection, runtime logs, and global automation emergency stop.
/// </summary>
public sealed partial class BackendStatusViewModel : ViewModelBase
{
    private readonly IHealthAndModelsApi _modelsApi;
    private readonly IDesktopEmergencyApi _emergencyApi;
    private bool _isSyncingModel;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(StatusBadgeState))]
    [NotifyPropertyChangedFor(nameof(HeaderModelStatus))]
    private bool _isBackendOnline;

    [ObservableProperty]
    private bool _isModelEngineReady;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(StatusBadgeState))]
    [NotifyPropertyChangedFor(nameof(HeaderModelStatus))]
    private bool _isModelAvailable;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HeaderModelStatus))]
    private string _activeModel = "None";

    [ObservableProperty]
    private string _selectedModel = string.Empty;

    [ObservableProperty]
    private string _logsText = "Open Settings or click Refresh to load backend logs.";

    [ObservableProperty]
    private string _logFilePath = string.Empty;

    [ObservableProperty]
    private bool _isLoadingLogs;

    [ObservableProperty]
    private bool _isEmergencyStopActive;

    public ObservableCollection<string> InstalledModels { get; } = new();

    public string StatusBadgeState => !IsBackendOnline
        ? "ERROR"
        : (IsModelAvailable ? "HEALTHY" : "WAITING_APPROVAL");

    public string HeaderModelStatus => !IsBackendOnline
        ? "Backend offline"
        : (IsModelAvailable && !string.IsNullOrWhiteSpace(ActiveModel) && ActiveModel != "None"
            ? ActiveModel
            : "No local model");

    public event Func<string, Task>? ModelActivated;

    public BackendStatusViewModel(IHealthAndModelsApi modelsApi, IDesktopEmergencyApi emergencyApi)
    {
        _modelsApi = modelsApi ?? throw new ArgumentNullException(nameof(modelsApi));
        _emergencyApi = emergencyApi ?? throw new ArgumentNullException(nameof(emergencyApi));
        StatusMessage = "Initializing...";
    }

    public async Task RefreshStatusAsync(ModelsViewModel? models = null, TaskComposerViewModel? composer = null)
    {
        try
        {
            var health = await _modelsApi.GetHealthAsync();
            IsBackendOnline = health.Status == "ok";

            var modelStatus = await _modelsApi.GetModelsStatusAsync();
            IsModelEngineReady = modelStatus.Ready;
            IsModelAvailable = modelStatus.ModelAvailable;
            ActiveModel = (modelStatus.ModelAvailable && !string.IsNullOrWhiteSpace(modelStatus.ActiveModel))
                ? modelStatus.ActiveModel
                : "None";

            if (models != null)
            {
                models.ModelsDir = modelStatus.ModelsDir;
                models.ActiveModel = ActiveModel;
                models.AccelBackend = modelStatus.AccelBackend;
                await models.LoadLocalModelsAsync();
            }

            if (composer != null)
            {
                await composer.LoadProfilesAsync();
            }

            StatusMessage = IsModelAvailable
                ? $"Ready · {ActiveModel}"
                : "No local model installed";

            InstalledModels.ReplaceAll(modelStatus.InstalledModels);
            SyncSelectedModel();
        }
        catch
        {
            StatusMessage = "Backend unreachable.";
            IsBackendOnline = false;
            IsModelEngineReady = false;
            IsModelAvailable = false;
        }
    }

    private void SyncSelectedModel()
    {
        _isSyncingModel = true;
        try
        {
            if (!string.IsNullOrEmpty(ActiveModel) && InstalledModels.Contains(ActiveModel))
            {
                if (SelectedModel != ActiveModel)
                {
                    SelectedModel = ActiveModel;
                }
            }
            else if (InstalledModels.Count > 0 && string.IsNullOrEmpty(SelectedModel))
            {
                SelectedModel = InstalledModels[0];
            }
        }
        finally
        {
            _isSyncingModel = false;
        }
    }

    async partial void OnSelectedModelChanged(string value)
    {
        if (_isSyncingModel || string.IsNullOrWhiteSpace(value) || value == ActiveModel)
        {
            return;
        }

        try
        {
            StatusMessage = $"Switching active model to {value}...";
            var success = await _modelsApi.SetActiveModelAsync(value);
            if (success)
            {
                ActiveModel = value;
                StatusMessage = $"Ready · {value}";
                if (ModelActivated != null)
                {
                    await ModelActivated(value);
                }
            }
            else
            {
                StatusMessage = $"Failed to switch model to {value}";
            }
        }
        catch (Exception ex)
        {
            StatusMessage = $"Error switching model: {ex.Message}";
        }
    }

    [RelayCommand]
    public async Task LoadLogsAsync()
    {
        IsLoadingLogs = true;
        try
        {
            var resp = await _modelsApi.GetLogsAsync(200);
            LogFilePath = resp.LogFile ?? string.Empty;
            LogsText = resp.Lines != null && resp.Lines.Count > 0
                ? string.Join(Environment.NewLine, resp.Lines)
                : "No log entries recorded yet.";
        }
        catch (Exception ex)
        {
            LogsText = $"Failed to load logs: {ex.Message}";
        }
        finally
        {
            IsLoadingLogs = false;
        }
    }

    [RelayCommand]
    public async Task TriggerEmergencyStopAsync(string? reason = null)
    {
        var msg = string.IsNullOrWhiteSpace(reason)
            ? "Operator emergency stop triggered from UI"
            : reason;

        await RunBusyAsync(
            "ENGAGING EMERGENCY STOP...",
            async () =>
            {
                await _emergencyApi.TriggerEmergencyStopAsync(msg);
                IsEmergencyStopActive = true;
                StatusMessage = "EMERGENCY STOP ACTIVE: All desktop automation halted.";
            },
            ex => $"Failed to trigger emergency stop: {ex.Message}");
    }
}
