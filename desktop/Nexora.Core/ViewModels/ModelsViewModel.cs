using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Nexora.Desktop.Models;
using Nexora.Desktop.Services;

namespace Nexora.Desktop.ViewModels;

public partial class ModelsViewModel : ObservableObject
{
    private readonly INexoraApiClient _apiClient;
    private readonly HashSet<string> _promotedJobIds = new(StringComparer.Ordinal);
    private CancellationTokenSource? _pollCts;

    public ObservableCollection<LocalModelItemDto> LocalModels { get; } = new();
    public ObservableCollection<HuggingFaceFileEntryDto> HfFiles { get; } = new();
    public ObservableCollection<ModelDownloadJobDto> DownloadJobs { get; } = new();

    public int ActiveDownloadsCount => DownloadJobs.Count(j => j.IsActive);
    public bool HasActiveDownloads => ActiveDownloadsCount > 0;
    public bool HasNoDownloadJobs => DownloadJobs.Count == 0;

    public string ActiveDownloadBadgeText
    {
        get
        {
            var active = DownloadJobs.Where(j => j.IsActive).ToList();
            if (active.Count == 0) return string.Empty;
            if (active.Count == 1) return $"{active[0].ProgressPercent:0}%";
            return $"{active.Count}";
        }
    }

    public string DownloadStatusSummary
    {
        get
        {
            var active = DownloadJobs.Where(j => j.IsActive).ToList();
            if (active.Count > 0)
            {
                var totalSpeed = active.Sum(j => Math.Max(0, j.SpeedBps));
                var speedText = totalSpeed > 0 ? $" · {ByteFormat.FormatSize((long)totalSpeed)}/s" : string.Empty;
                return $"{active.Count} active{speedText}";
            }
            return DownloadJobs.Count > 0
                ? $"{DownloadJobs.Count} recent"
                : "No downloads yet";
        }
    }

    [ObservableProperty]
    private string _modelsDir = "data/models";

    [ObservableProperty]
    private string _activeModel = string.Empty;

    [ObservableProperty]
    private string _accelBackend = "cpu";

    [ObservableProperty]
    private string _hfRepoId = string.Empty;

    [ObservableProperty]
    private string _hfRevision = "main";

    [ObservableProperty]
    private string _airLlmRepoId = string.Empty;

    [ObservableProperty]
    private string _airLlmCompression = "none";

    public IReadOnlyList<string> AirLlmCompressionOptions { get; } = new[] { "none", "4bit", "8bit" };

    [ObservableProperty]
    private bool _isBusy;

    [ObservableProperty]
    private string _statusMessage = "Ready";

    public event Action? InventoryChanged;

    public ModelsViewModel(INexoraApiClient apiClient)
    {
        _apiClient = apiClient ?? throw new ArgumentNullException(nameof(apiClient));
    }

    [RelayCommand]
    public async Task LoadLocalModelsAsync()
    {
        try
        {
            var resp = await _apiClient.ListLocalModelsAsync();
            ModelsDir = resp.ModelsDir;
            LocalModels.Clear();
            foreach (var item in resp.Models)
            {
                LocalModels.Add(item);
            }
            StatusMessage = $"{LocalModels.Count} model(s) configured (GGUF dir: '{ModelsDir}')";
        }
        catch (Exception ex)
        {
            StatusMessage = $"Failed scanning local models: {ex.Message}";
        }
    }

    [RelayCommand]
    public async Task RegisterAirLlmModelAsync()
    {
        if (string.IsNullOrWhiteSpace(AirLlmRepoId) || IsBusy)
        {
            if (string.IsNullOrWhiteSpace(AirLlmRepoId))
            {
                StatusMessage = "Enter a Hugging Face repo ID (e.g. meta-llama/Meta-Llama-3-70B-Instruct).";
            }
            return;
        }
        IsBusy = true;
        try
        {
            var resp = await _apiClient.RegisterAirLlmModelAsync(
                AirLlmRepoId.Trim(),
                string.IsNullOrWhiteSpace(AirLlmCompression) ? "none" : AirLlmCompression.Trim());
            AirLlmRepoId = string.Empty;
            await LoadLocalModelsAsync();
            StatusMessage = string.IsNullOrWhiteSpace(resp.Warning)
                ? $"Registered AirLLM model '{resp.Model.Name}'."
                : $"Registered '{resp.Model.Name}' ({resp.Warning})";
            InventoryChanged?.Invoke();
        }
        catch (Exception ex)
        {
            StatusMessage = $"Failed registering AirLLM model: {ex.Message}";
        }
        finally
        {
            IsBusy = false;
        }
    }

    [RelayCommand]
    public async Task ApplyModelsDirectoryAsync()
    {
        if (string.IsNullOrWhiteSpace(ModelsDir)) return;
        IsBusy = true;
        try
        {
            var res = await _apiClient.SetModelsDirectoryAsync(ModelsDir.Trim());
            ModelsDir = res.ModelsDir;
            await LoadLocalModelsAsync();
            InventoryChanged?.Invoke();
        }
        catch (Exception ex)
        {
            StatusMessage = $"Failed updating models directory: {ex.Message}";
        }
        finally
        {
            IsBusy = false;
        }
    }

    [RelayCommand]
    public async Task ActivateModelAsync(LocalModelItemDto? item)
    {
        if (item == null || IsBusy) return;
        IsBusy = true;
        StatusMessage = $"Loading '{item.Name}'...";
        try
        {
            var ok = await _apiClient.SetActiveModelAsync(item.Name);
            if (ok)
            {
                ActiveModel = item.Name;
                await LoadLocalModelsAsync();
                StatusMessage = $"Active & loaded: '{item.Name}'";
                InventoryChanged?.Invoke();
            }
        }
        catch (Exception ex)
        {
            StatusMessage = $"Failed activating model: {ex.Message}";
        }
        finally
        {
            IsBusy = false;
        }
    }

    [RelayCommand]
    public async Task DeleteModelAsync(LocalModelItemDto? item)
    {
        if (item == null) return;
        try
        {
            var deleted = await _apiClient.DeleteLocalModelAsync(item.Name);
            if (deleted)
            {
                LocalModels.Remove(item);
                StatusMessage = $"Deleted '{item.Name}'";
                InventoryChanged?.Invoke();
            }
        }
        catch (Exception ex)
        {
            StatusMessage = $"Failed deleting model: {ex.Message}";
        }
    }

    [RelayCommand]
    public async Task BrowseHuggingFaceRepoAsync()
    {
        if (string.IsNullOrWhiteSpace(HfRepoId))
        {
            StatusMessage = "Enter a Hugging Face repository ID (e.g. owner/repo-GGUF).";
            return;
        }

        IsBusy = true;
        StatusMessage = $"Querying Hugging Face repo '{HfRepoId.Trim()}'...";
        try
        {
            var rev = string.IsNullOrWhiteSpace(HfRevision) ? "main" : HfRevision.Trim();
            var res = await _apiClient.ListHuggingFaceFilesAsync(HfRepoId.Trim(), rev);
            HfFiles.Clear();
            foreach (var f in res.Files)
            {
                HfFiles.Add(f);
            }
            StatusMessage = $"Found {HfFiles.Count} GGUF artifact(s) in '{res.RepoId}'.";
        }
        catch (Exception ex)
        {
            StatusMessage = $"Hugging Face lookup failed: {ex.Message}";
        }
        finally
        {
            IsBusy = false;
        }
    }

    [RelayCommand]
    public async Task DownloadHfFileAsync(HuggingFaceFileEntryDto? file)
    {
        if (file == null || string.IsNullOrWhiteSpace(HfRepoId)) return;
        try
        {
            var rev = string.IsNullOrWhiteSpace(HfRevision) ? "main" : HfRevision.Trim();
            var job = await _apiClient.StartModelDownloadAsync(HfRepoId.Trim(), file.Filename, rev);
            DownloadJobs.Insert(0, job);
            NotifyDownloadPropertiesChanged();
            StatusMessage = $"Started download '{file.Filename}' ({job.JobId}).";
            StartDownloadPollingIfNeeded();
        }
        catch (Exception ex)
        {
            StatusMessage = $"Download failed to start: {ex.Message}";
        }
    }

    [RelayCommand]
    public async Task RefreshDownloadsAsync()
    {
        try
        {
            var jobs = await _apiClient.ListModelDownloadsAsync();
            bool newlyReady = false;
            DownloadJobs.Clear();
            foreach (var j in jobs)
            {
                DownloadJobs.Add(j);
                if (string.Equals(j.Status, "ready", StringComparison.OrdinalIgnoreCase)
                    && _promotedJobIds.Add(j.JobId))
                {
                    newlyReady = true;
                }
            }
            NotifyDownloadPropertiesChanged();
            if (HasActiveDownloads)
            {
                StartDownloadPollingIfNeeded();
            }
            if (newlyReady)
            {
                await LoadLocalModelsAsync();
                InventoryChanged?.Invoke();
            }
        }
        catch (Exception ex)
        {
            StatusMessage = $"Failed refreshing downloads: {ex.Message}";
        }
    }

    [RelayCommand]
    public async Task CancelDownloadAsync(ModelDownloadJobDto? job)
    {
        if (job == null) return;
        try
        {
            await _apiClient.CancelModelDownloadAsync(job.JobId);
            await RefreshDownloadsAsync();
        }
        catch (Exception ex)
        {
            StatusMessage = $"Failed cancelling download: {ex.Message}";
        }
    }

    private void NotifyDownloadPropertiesChanged()
    {
        OnPropertyChanged(nameof(ActiveDownloadsCount));
        OnPropertyChanged(nameof(HasActiveDownloads));
        OnPropertyChanged(nameof(HasNoDownloadJobs));
        OnPropertyChanged(nameof(ActiveDownloadBadgeText));
        OnPropertyChanged(nameof(DownloadStatusSummary));
    }

    private void StartDownloadPollingIfNeeded()
    {
        if (!HasActiveDownloads || _pollCts is { IsCancellationRequested: false })
        {
            return;
        }

        _pollCts?.Dispose();
        var cts = new CancellationTokenSource();
        _pollCts = cts;
        _ = PollDownloadsLoopAsync(cts);
    }

    private async Task PollDownloadsLoopAsync(CancellationTokenSource cts)
    {
        try
        {
            while (!cts.IsCancellationRequested && HasActiveDownloads)
            {
                await Task.Delay(600, cts.Token);
                await RefreshDownloadsAsync();
            }
        }
        catch (OperationCanceledException)
        {
        }
        finally
        {
            if (ReferenceEquals(_pollCts, cts))
            {
                _pollCts = null;
            }
            cts.Dispose();
        }
    }
}
