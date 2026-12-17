using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Nexora.Desktop.Models;
using Nexora.Desktop.Services;

namespace Nexora.Desktop.ViewModels;

public partial class GeneratedToolsViewModel : ViewModelBase
{
    private readonly IToolsAndSandboxApi _apiClient;

    [ObservableProperty]
    private GeneratedToolRecordDto? _selectedTool;

    [ObservableProperty]
    private SandboxRunResultDto? _selectedEvidence;

    [ObservableProperty]
    private ToolValidationReportDto? _latestValidationReport;

    [ObservableProperty]
    private SandboxRunResultDto? _latestTrialResult;

    [ObservableProperty]
    private string _proposalName = string.Empty;

    [ObservableProperty]
    private string _proposalDescription = string.Empty;

    [ObservableProperty]
    private string _proposalCode = string.Empty;

    [ObservableProperty]
    private string _proposalTestInputs = "{}";

    [ObservableProperty]
    private string _proposalExpectedOutput = string.Empty;

    [ObservableProperty]
    private string _toolSearchQuery = string.Empty;

    [ObservableProperty]
    private string _selectedSourceFilter = "All";

    public ObservableCollection<GeneratedToolRecordDto> Tools { get; } = new();
    public ObservableCollection<SandboxRunResultDto> EvidenceRuns { get; } = new();
    public ObservableCollection<string> ToolVersions { get; } = new();
    public ObservableCollection<CentralToolItemDto> RegisteredTools { get; } = new();
    public ObservableCollection<CentralToolItemDto> FilteredRegisteredTools { get; } = new();
    public ObservableCollection<ToolExecutionEntryDto> ExecutionHistory { get; } = new();

    public IReadOnlyList<string> SourceFilterOptions { get; } = new[] { "All", "Native", "MCP", "Generated" };
    public string MarketplaceSummaryLabel => $"{RegisteredTools.Count} tools · {RegisteredTools.Count(t => t.Enabled)} enabled";

    partial void OnToolSearchQueryChanged(string value) => ApplyToolFilters();
    partial void OnSelectedSourceFilterChanged(string value) => ApplyToolFilters();

    public GeneratedToolsViewModel(IToolsAndSandboxApi apiClient)
    {
        _apiClient = apiClient ?? throw new ArgumentNullException(nameof(apiClient));
    }

    [RelayCommand]
    public Task LoadAllAsync() => RunBusyAsync(
        "Loading generated tools and sandbox evidence...",
        async () =>
        {
            Tools.ReplaceAll(await _apiClient.ListGeneratedToolsAsync());
            EvidenceRuns.ReplaceAll(await _apiClient.ListSandboxEvidenceAsync(50));
            await LoadMarketplaceInternalAsync();
            StatusMessage = $"Loaded {Tools.Count} tools, {EvidenceRuns.Count} evidence records.";
        },
        ex => $"Failed to load data: {ex.Message}");

    [RelayCommand]
    public Task LoadMarketplaceAsync() => RunBusyAsync(
        busyMessage: null,
        async () =>
        {
            await LoadMarketplaceInternalAsync();
            StatusMessage = $"Loaded {RegisteredTools.Count} tools and {ExecutionHistory.Count} execution entries.";
        },
        ex => $"Failed to load tool marketplace: {ex.Message}");

    private async Task LoadMarketplaceInternalAsync()
    {
        RegisteredTools.ReplaceAll(await _apiClient.GetRegisteredToolsAsync());
        ApplyToolFilters();
        ExecutionHistory.ReplaceAll(await _apiClient.GetToolExecutionHistoryAsync(limit: 100));
    }

    private void ApplyToolFilters()
    {
        var query = (ToolSearchQuery ?? string.Empty).Trim();
        var src = (SelectedSourceFilter ?? "All").Trim();
        var filtered = RegisteredTools.Where(item =>
            (string.Equals(src, "All", StringComparison.OrdinalIgnoreCase)
                || string.Equals(item.Source, src, StringComparison.OrdinalIgnoreCase))
            && (string.IsNullOrEmpty(query)
                || item.Name.Contains(query, StringComparison.OrdinalIgnoreCase)
                || item.Description.Contains(query, StringComparison.OrdinalIgnoreCase)
                || item.Category.Contains(query, StringComparison.OrdinalIgnoreCase)));

        FilteredRegisteredTools.ReplaceAll(filtered);
        OnPropertyChanged(nameof(MarketplaceSummaryLabel));
    }

    [RelayCommand]
    public Task ToggleRegisteredToolAsync(CentralToolItemDto? item) => item == null
        ? Task.CompletedTask
        : PatchRegisteredToolAsync(
            item,
            new CentralToolPatchRequestDto { Enabled = !item.Enabled },
            updated => $"Tool '{updated.Name}' is now {(updated.Enabled ? "enabled" : "disabled")}.",
            $"Failed updating tool '{item.Name}'");

    [RelayCommand]
    public Task CycleRegisteredToolRiskAsync(CentralToolItemDto? item)
    {
        if (item == null)
        {
            return Task.CompletedTask;
        }

        var nextRisk = item.RiskLevel switch
        {
            "SAFE" => "CONTROLLED",
            "CONTROLLED" => "SENSITIVE",
            _ => "SAFE"
        };
        return PatchRegisteredToolAsync(
            item,
            new CentralToolPatchRequestDto { RiskLevel = nextRisk },
            updated => $"Tool '{updated.Name}' risk level set to {updated.RiskLevel}.",
            "Failed updating risk level");
    }

    private async Task PatchRegisteredToolAsync(
        CentralToolItemDto item,
        CentralToolPatchRequestDto patch,
        Func<CentralToolItemDto, string> successMessage,
        string errorPrefix)
    {
        try
        {
            var updated = await _apiClient.PatchRegisteredToolAsync(item.Name, patch);
            if (updated == null)
            {
                return;
            }

            for (var i = 0; i < RegisteredTools.Count; i++)
            {
                if (RegisteredTools[i].Name == updated.Name)
                {
                    RegisteredTools[i] = updated;
                    break;
                }
            }
            ApplyToolFilters();
            StatusMessage = successMessage(updated);
        }
        catch (Exception ex)
        {
            StatusMessage = $"{errorPrefix}: {ex.Message}";
        }
    }

    [RelayCommand]
    public async Task SelectToolAsync(GeneratedToolRecordDto? tool)
    {
        SelectedTool = tool;
        ToolVersions.Clear();
        if (tool == null)
        {
            return;
        }

        try
        {
            ToolVersions.ReplaceAll(await _apiClient.ListGeneratedToolVersionsAsync(tool.Manifest.Name));
        }
        catch (Exception ex)
        {
            StatusMessage = $"Failed to load versions: {ex.Message}";
        }
    }

    private bool ValidateProposalInputs()
    {
        if (!string.IsNullOrWhiteSpace(ProposalName) && !string.IsNullOrWhiteSpace(ProposalCode))
        {
            return true;
        }

        StatusMessage = "Tool Name and Code are required.";
        return false;
    }

    [RelayCommand]
    public Task ValidateProposalAsync()
    {
        if (!ValidateProposalInputs())
        {
            return Task.CompletedTask;
        }

        return RunBusyAsync(
            "Validating proposal statically via AST...",
            async () =>
            {
                LatestValidationReport = await _apiClient.ValidateToolProposalAsync(BuildCurrentProposal());
                StatusMessage = LatestValidationReport is { IsValid: true }
                    ? "AST Security Validation Passed cleanly."
                    : $"Validation Errors: {(LatestValidationReport?.Errors != null ? string.Join(", ", LatestValidationReport.Errors) : "Validation failed")}";
            },
            ex => $"Validation request failed: {ex.Message}");
    }

    [RelayCommand]
    public Task RunTrialAsync()
    {
        if (!ValidateProposalInputs())
        {
            return Task.CompletedTask;
        }

        return RunBusyAsync(
            "Executing trial in isolated Windows Job Object sandbox...",
            async () =>
            {
                var trialReq = new TrialRunRequestDto
                {
                    Proposal = BuildCurrentProposal(),
                    Mode = "test",
                };

                LatestTrialResult = await _apiClient.RunSandboxTrialAsync(trialReq);
                if (LatestTrialResult != null)
                {
                    StatusMessage = $"Trial Complete: {LatestTrialResult.Status} in {LatestTrialResult.ExecutionTimeMs}ms (Peak RAM: {LatestTrialResult.PeakMemoryBytes / 1024 / 1024}MB)";
                    EvidenceRuns.ReplaceAll(await _apiClient.ListSandboxEvidenceAsync(50));
                }
            },
            ex => $"Sandbox trial execution failed: {ex.Message}");
    }

    [RelayCommand]
    public Task PromoteProposalAsync()
    {
        if (LatestTrialResult == null)
        {
            StatusMessage = "Cannot promote: No successful trial run evidence available.";
            return Task.CompletedTask;
        }
        if (LatestTrialResult.Status != "TESTS_PASSED")
        {
            StatusMessage = $"Cannot promote: Trial status is '{LatestTrialResult.Status}', must be 'TESTS_PASSED'.";
            return Task.CompletedTask;
        }

        return RunBusyAsync(
            "Promoting generated tool to catalog...",
            async () =>
            {
                var promoted = await _apiClient.PromoteToolAsync(new ToolPromotionRequestDto
                {
                    Proposal = BuildCurrentProposal(),
                    EvidenceRunId = LatestTrialResult.RunId,
                    Reviewer = "operator",
                });
                if (promoted != null)
                {
                    await LoadAllAsync();
                    SelectedTool = Tools.FirstOrDefault(t => t.Manifest.Name == promoted.Manifest.Name);
                    StatusMessage = $"Successfully promoted '{promoted.Manifest.Name}' v{promoted.Manifest.Version} to catalog.";
                }
            },
            ex => $"Promotion failed: {ex.Message}");
    }

    [RelayCommand]
    public Task ToggleToolEnabledAsync(GeneratedToolRecordDto? tool)
    {
        var target = tool ?? SelectedTool;
        if (target == null)
        {
            return Task.CompletedTask;
        }

        var newState = !target.IsEnabled;
        return RunBusyAsync(
            $"Updating tool {target.Manifest.Name} enabled state to {newState}...",
            async () =>
            {
                var updated = await _apiClient.UpdateGeneratedToolAsync(
                    target.Manifest.Name,
                    new ToolUpdateRequestDto { IsEnabled = newState });
                if (updated != null)
                {
                    target.IsEnabled = updated.IsEnabled;
                    StatusMessage = $"Tool {target.Manifest.Name} is now {(updated.IsEnabled ? "Enabled" : "Disabled")}.";
                }
            },
            ex => $"Failed to update tool: {ex.Message}");
    }

    [RelayCommand]
    public Task RollbackToolVersionAsync(string? targetVersion)
    {
        if (SelectedTool == null || string.IsNullOrWhiteSpace(targetVersion))
        {
            return Task.CompletedTask;
        }

        var toolName = SelectedTool.Manifest.Name;
        return RunBusyAsync(
            $"Rolling back {toolName} to version {targetVersion}...",
            async () =>
            {
                var updated = await _apiClient.UpdateGeneratedToolAsync(
                    toolName,
                    new ToolUpdateRequestDto { TargetVersion = targetVersion });
                if (updated != null)
                {
                    await LoadAllAsync();
                    SelectedTool = updated;
                    StatusMessage = $"Rolled back {updated.Manifest.Name} to v{updated.Manifest.Version}.";
                }
            },
            ex => $"Rollback failed: {ex.Message}");
    }

    [RelayCommand]
    public Task DeleteToolAsync(GeneratedToolRecordDto? tool)
    {
        var target = tool ?? SelectedTool;
        if (target == null)
        {
            return Task.CompletedTask;
        }

        var toolName = target.Manifest.Name;
        return RunBusyAsync(
            $"Deleting generated tool {toolName}...",
            async () =>
            {
                if (await _apiClient.DeleteGeneratedToolAsync(toolName))
                {
                    SelectedTool = null;
                    await LoadAllAsync();
                    StatusMessage = $"Deleted tool {toolName}.";
                }
                else
                {
                    StatusMessage = $"Failed to delete tool {toolName}.";
                }
            },
            ex => $"Delete request failed: {ex.Message}");
    }

    private GeneratedToolProposalDto BuildCurrentProposal()
    {
        Dictionary<string, object?> parsedInputs = new();
        try
        {
            if (!string.IsNullOrWhiteSpace(ProposalTestInputs))
            {
                parsedInputs = JsonSerializer.Deserialize<Dictionary<string, object?>>(ProposalTestInputs) ?? new();
            }
        }
        catch
        {
            // Fallback to empty input dictionary if user entered invalid JSON
        }

        return new GeneratedToolProposalDto
        {
            Name = ProposalName.Trim(),
            Description = ProposalDescription.Trim(),
            Code = ProposalCode,
            InputSchema = new Dictionary<string, object?> { ["type"] = "object" },
            OutputSchema = new Dictionary<string, object?> { ["type"] = "object" },
            TestCases = new List<TestCaseDto>
            {
                new()
                {
                    Name = "pos_verification",
                    Inputs = parsedInputs,
                    ExpectedOutput = string.IsNullOrWhiteSpace(ProposalExpectedOutput) ? null : ProposalExpectedOutput,
                    IsNegative = false,
                },
                new()
                {
                    Name = "neg_verification",
                    Inputs = new Dictionary<string, object?>(),
                    ExpectedOutput = null,
                    IsNegative = true,
                },
            },
        };
    }
}
