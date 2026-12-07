using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.Globalization;
using System.Text.Json;
using System.Threading.Tasks;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Nexora.Desktop.Models;
using Nexora.Desktop.Services;
using TaskStatus = Nexora.Desktop.Models.TaskStatus;

namespace Nexora.Desktop.ViewModels;

public record ExecutionTraceEntry(
    string ToolName,
    StepStatus Status,
    string OutputSummary,
    string? ErrorText,
    string DurationLabel)
{
    public bool HasOutput => !string.IsNullOrWhiteSpace(OutputSummary);
    public bool HasError => !string.IsNullOrWhiteSpace(ErrorText);
}

public partial class TaskDetailViewModel : ViewModelBase
{
    private readonly ITaskApi _taskApi;
    private readonly IResearchApi? _researchApi;
    private readonly ITaskPoller _taskPoller;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasCurrentTask))]
    [NotifyPropertyChangedFor(nameof(CurrentTaskId))]
    [NotifyPropertyChangedFor(nameof(CurrentTaskStatus))]
    [NotifyPropertyChangedFor(nameof(CurrentTaskPrompt))]
    [NotifyPropertyChangedFor(nameof(CurrentTaskRouting))]
    [NotifyPropertyChangedFor(nameof(CurrentTaskSteps))]
    [NotifyPropertyChangedFor(nameof(CanCancel))]
    [NotifyPropertyChangedFor(nameof(CurrentTaskError))]
    [NotifyPropertyChangedFor(nameof(HasTaskError))]
    [NotifyPropertyChangedFor(nameof(CurrentTaskResultSummary))]
    [NotifyPropertyChangedFor(nameof(HasResultSummary))]
    [NotifyPropertyChangedFor(nameof(HasPendingApproval))]
    [NotifyPropertyChangedFor(nameof(PendingApprovalToolName))]
    [NotifyPropertyChangedFor(nameof(PendingApprovalSummary))]
    private AgentTask? _currentTask;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(CanCancel))]
    private bool _isCancelling;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(CanDecideApproval))]
    private bool _isDecidingApproval;

    [ObservableProperty]
    private bool _hasResearchEvidence;

    [ObservableProperty]
    private bool _hasQuarantinedDownloads;

    public ObservableCollection<ResearchEvidenceDto> ResearchEvidence { get; } = new();
    public ObservableCollection<QuarantineItemDto> QuarantinedDownloads { get; } = new();
    public ObservableCollection<ExecutionTraceEntry> ExecutionTraceItems { get; } = new();

    public bool HasCurrentTask => CurrentTask != null;
    public string CurrentTaskId => CurrentTask?.TaskId ?? string.Empty;
    public TaskStatus CurrentTaskStatus => CurrentTask?.Status ?? TaskStatus.SUBMITTED;
    public string CurrentTaskPrompt => CurrentTask?.Prompt ?? string.Empty;
    public RouteSelection? CurrentTaskRouting => CurrentTask?.Routing;
    public IReadOnlyList<PlanStep> CurrentTaskSteps => (IReadOnlyList<PlanStep>?)CurrentTask?.Plan?.Steps ?? Array.Empty<PlanStep>();
    public bool CanCancel => CurrentTask != null && !IsCancelling && CurrentTask.Status is not (TaskStatus.COMPLETED or TaskStatus.FAILED or TaskStatus.CANCELLED);
    public bool HasExecutionTrace => ExecutionTraceItems.Count > 0;
    public string? CurrentTaskError => CurrentTask?.ErrorMessage;
    public bool HasTaskError => !string.IsNullOrWhiteSpace(CurrentTaskError);
    public string? CurrentTaskResultSummary => CurrentTask?.ResultSummary;
    public bool HasResultSummary => !string.IsNullOrWhiteSpace(CurrentTaskResultSummary);
    public bool HasPendingApproval => CurrentTask?.Status == TaskStatus.WAITING_APPROVAL && CurrentTask?.PendingApproval != null;
    public string PendingApprovalToolName => CurrentTask?.PendingApproval?.ToolName ?? string.Empty;
    public string PendingApprovalSummary => CurrentTask?.PendingApproval != null
        ? $"Step {CurrentTask.PendingApproval.StepId} requires operator approval to run '{CurrentTask.PendingApproval.ToolName}'."
        : string.Empty;
    public bool CanDecideApproval => HasPendingApproval && !IsDecidingApproval;

    public event Action<ActionApproval>? ApprovalRequested;

    public TaskDetailViewModel(INexoraApiClient apiClient, ITaskPoller taskPoller)
        : this(apiClient, taskPoller, apiClient)
    {
    }

    public TaskDetailViewModel(ITaskApi taskApi, ITaskPoller taskPoller, IResearchApi? researchApi = null)
    {
        _taskApi = taskApi ?? throw new ArgumentNullException(nameof(taskApi));
        _taskPoller = taskPoller ?? throw new ArgumentNullException(nameof(taskPoller));
        _researchApi = researchApi;

        _taskPoller.TaskUpdated += OnTaskUpdated;
        _taskPoller.ApprovalRequired += OnApprovalRequired;
    }

    public void LoadTask(AgentTask task)
    {
        CurrentTask = task;
        if (task.Status is TaskStatus.SUBMITTED or TaskStatus.PARSING or TaskStatus.PLANNING or TaskStatus.APPROVED or TaskStatus.EXECUTING)
        {
            _taskPoller.StartPolling(task.TaskId);
        }
    }

    partial void OnCurrentTaskChanged(AgentTask? value)
    {
        ExecutionTraceItems.Clear();
        if (value?.ExecutionTrace != null)
        {
            foreach (var trace in value.ExecutionTrace)
            {
                ExecutionTraceItems.Add(new ExecutionTraceEntry(
                    trace.ToolName,
                    trace.Status,
                    FormatTraceOutput(trace.Output),
                    trace.Error,
                    $"{trace.DurationMs:0} ms"));
            }
        }
        OnPropertyChanged(nameof(HasExecutionTrace));

        _ = RefreshResearchAsync();
    }

    private static string FormatTraceOutput(object? output)
    {
        if (output == null)
        {
            return string.Empty;
        }

        var raw = (output is JsonElement elem ? FormatJsonElementAsText(elem) : output.ToString() ?? string.Empty).Trim();
        const int maxLength = 2500;
        return raw.Length <= maxLength ? raw : $"{raw[..maxLength]}\n... (truncated)";
    }

    private static string FormatJsonElementAsText(JsonElement elem) => elem.ValueKind switch
    {
        JsonValueKind.String => elem.GetString() ?? string.Empty,
        JsonValueKind.Number or JsonValueKind.True or JsonValueKind.False => elem.ToString(),
        JsonValueKind.Array => FormatJsonArray(elem),
        JsonValueKind.Object => FormatJsonObject(elem),
        _ => string.Empty
    };

    private static string FormatJsonArray(JsonElement elem)
    {
        var items = new List<string>();
        foreach (var item in elem.EnumerateArray())
        {
            var line = FormatJsonElementAsText(item).Trim();
            if (!string.IsNullOrEmpty(line))
            {
                items.Add($"- {line}");
            }
            if (items.Count >= 30) break;
        }
        return string.Join(Environment.NewLine, items);
    }

    private static string FormatJsonObject(JsonElement elem)
    {
        var lines = new List<string>();
        foreach (var prop in elem.EnumerateObject())
        {
            if (prop.Value.ValueKind is JsonValueKind.Null or JsonValueKind.Undefined)
            {
                continue;
            }
            var val = FormatJsonElementAsText(prop.Value).Trim();
            if (string.IsNullOrEmpty(val))
            {
                continue;
            }
            var key = CultureInfo.InvariantCulture.TextInfo.ToTitleCase(prop.Name.Replace('_', ' '));
            lines.Add(val.Contains('\n') ? $"{key}:\n{val}" : $"{key}: {val}");
        }
        return string.Join(Environment.NewLine, lines);
    }

    [RelayCommand]
    public async Task RefreshResearchAsync()
    {
        if (CurrentTask == null || _researchApi == null)
        {
            ResearchEvidence.Clear();
            QuarantinedDownloads.Clear();
            HasResearchEvidence = false;
            HasQuarantinedDownloads = false;
            return;
        }

        try
        {
            var evidenceList = await _researchApi.ListTaskEvidenceAsync(CurrentTask.TaskId);
            ResearchEvidence.ReplaceAll(evidenceList);
            HasResearchEvidence = ResearchEvidence.Count > 0;

            var downloads = await _researchApi.ListQuarantinedDownloadsAsync(CurrentTask.TaskId);
            QuarantinedDownloads.ReplaceAll(downloads);
            HasQuarantinedDownloads = QuarantinedDownloads.Count > 0;
        }
        catch
        {
            // Ignore background refresh errors
        }
    }

    private void OnTaskUpdated(AgentTask updatedTask) => CurrentTask = updatedTask;

    private void OnApprovalRequired(AgentTask task)
    {
        if (task.PendingApproval != null)
        {
            ApprovalRequested?.Invoke(task.PendingApproval);
        }
    }

    [RelayCommand]
    private Task ApprovePendingAsync() => DecidePendingAsync(approved: true);

    [RelayCommand]
    private Task RejectPendingAsync() => DecidePendingAsync(approved: false);

    private async Task DecidePendingAsync(bool approved)
    {
        if (CurrentTask?.PendingApproval == null || IsDecidingApproval)
        {
            return;
        }

        IsDecidingApproval = true;
        ErrorMessage = null;
        try
        {
            var updated = await _taskApi.DecideApprovalAsync(
                CurrentTask.TaskId,
                CurrentTask.PendingApproval.ApprovalId,
                approved);
            LoadTask(updated);
        }
        catch (Exception ex)
        {
            ErrorMessage = $"Approval decision failed: {ex.Message}";
        }
        finally
        {
            IsDecidingApproval = false;
        }
    }

    [RelayCommand]
    private async Task CancelTaskAsync()
    {
        if (CurrentTask == null || IsCancelling)
        {
            return;
        }

        IsCancelling = true;
        ErrorMessage = null;
        try
        {
            var cancelled = await _taskApi.CancelTaskAsync(CurrentTask.TaskId);
            CurrentTask = cancelled;
            _taskPoller.StopPolling();
        }
        catch (Exception ex)
        {
            ErrorMessage = $"Failed to cancel task: {ex.Message}";
        }
        finally
        {
            IsCancelling = false;
        }
    }
}
