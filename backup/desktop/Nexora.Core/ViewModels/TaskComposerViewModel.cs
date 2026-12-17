using System;
using System.Collections.ObjectModel;
using System.Linq;
using System.Threading.Tasks;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Nexora.Desktop.Models;
using Nexora.Desktop.Services;

namespace Nexora.Desktop.ViewModels;

public partial class TaskComposerViewModel : ObservableObject
{
    private readonly ITaskApi _taskApi;
    private readonly IHealthAndModelsApi _modelsApi;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(CanSubmit))]
    private string _prompt = string.Empty;

    [ObservableProperty]
    private string? _selectedProfileId;

    [ObservableProperty]
    private string _executionMode = "auto";

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(CanSubmit))]
    private bool _isSubmitting;

    [ObservableProperty]
    private string? _errorMessage;

    public bool CanSubmit => !string.IsNullOrWhiteSpace(Prompt) && !IsSubmitting;

    public ObservableCollection<ModelProfileStatus> AvailableProfiles { get; } = new();

    public event Action<AgentTask>? TaskCreated;

    public TaskComposerViewModel(INexoraApiClient apiClient)
        : this(apiClient, apiClient)
    {
    }

    public TaskComposerViewModel(ITaskApi taskApi, IHealthAndModelsApi modelsApi)
    {
        _taskApi = taskApi ?? throw new ArgumentNullException(nameof(taskApi));
        _modelsApi = modelsApi ?? throw new ArgumentNullException(nameof(modelsApi));
    }

    public async Task LoadProfilesAsync()
    {
        try
        {
            var response = await _modelsApi.GetModelProfilesAsync();
            AvailableProfiles.ReplaceAll(
                response.Profiles.Where(p => p.Enabled && p.Installed && p.Role != "router"));
        }
        catch (Exception ex)
        {
            ErrorMessage = $"Failed to load model profiles: {ex.Message}";
        }
    }

    [RelayCommand]
    private async Task SubmitTaskAsync()
    {
        if (string.IsNullOrWhiteSpace(Prompt) || IsSubmitting)
        {
            return;
        }

        IsSubmitting = true;
        ErrorMessage = null;
        try
        {
            var task = await _taskApi.CreateTaskAsync(Prompt.Trim(), profileId: null, executionMode: "auto");
            Prompt = string.Empty;
            TaskCreated?.Invoke(task);
        }
        catch (Exception ex)
        {
            ErrorMessage = $"Task submission failed: {ex.Message}";
        }
        finally
        {
            IsSubmitting = false;
        }
    }
}
