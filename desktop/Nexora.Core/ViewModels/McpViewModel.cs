using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.Linq;
using System.Threading.Tasks;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Nexora.Desktop.Models;
using Nexora.Desktop.Services;

namespace Nexora.Desktop.ViewModels;

public partial class McpViewModel : ViewModelBase
{
    private readonly IMcpApi _apiClient;

    [ObservableProperty]
    private McpServerRecordDto? _selectedServer;

    [ObservableProperty]
    private McpVaultItemSummaryDto? _selectedSecret;

    [ObservableProperty]
    private string _pingLatencyText = string.Empty;

    [ObservableProperty]
    private string _newServerId = string.Empty;

    [ObservableProperty]
    private string _newServerName = string.Empty;

    [ObservableProperty]
    private string _newServerDescription = string.Empty;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsRemoteTransport))]
    [NotifyPropertyChangedFor(nameof(IsStdioTransport))]
    private string _newServerTransport = "stdio";

    public IReadOnlyList<string> TransportOptions { get; } = new[] { "stdio", "http", "sse" };

    public bool IsRemoteTransport => string.Equals(NewServerTransport, "http", StringComparison.OrdinalIgnoreCase)
        || string.Equals(NewServerTransport, "sse", StringComparison.OrdinalIgnoreCase);

    public bool IsStdioTransport => !IsRemoteTransport;

    [ObservableProperty]
    private string _newServerCommand = string.Empty;

    [ObservableProperty]
    private string _newServerArgs = string.Empty;

    [ObservableProperty]
    private string _newServerEnv = string.Empty;

    [ObservableProperty]
    private string _newServerWorkingDir = string.Empty;

    [ObservableProperty]
    private string _newServerUrl = string.Empty;

    [ObservableProperty]
    private string _newServerHeaders = string.Empty;

    [ObservableProperty]
    private McpInspectionReportDto? _inspectionReport;

    [ObservableProperty]
    private McpTestConnectionResultDto? _testResult;

    [ObservableProperty]
    private bool _isOnboardInspecting;

    [ObservableProperty]
    private bool _isOnboardTesting;

    [ObservableProperty]
    private string _newSecretKey = string.Empty;

    [ObservableProperty]
    private string _newSecretValue = string.Empty;

    [ObservableProperty]
    private string _newSecretDescription = string.Empty;

    public ObservableCollection<McpServerRecordDto> Servers { get; } = new();
    public ObservableCollection<McpToolDefinitionDto> AdvertisedTools { get; } = new();
    public ObservableCollection<McpVaultItemSummaryDto> VaultSecrets { get; } = new();

    public bool HasSelectedServer => SelectedServer != null;
    public bool NoSelectedServer => SelectedServer == null;
    public bool HasNoServers => Servers.Count == 0;
    public bool HasNoAdvertisedTools => AdvertisedTools.Count == 0;
    public bool HasNoVaultSecrets => VaultSecrets.Count == 0;
    public bool HasInspectionReport => InspectionReport != null;
    public bool HasTestResult => TestResult != null;
    public bool HasStatusMessage => !string.IsNullOrWhiteSpace(StatusMessage);

    partial void OnSelectedServerChanged(McpServerRecordDto? value) => SyncSelectedServerDetails(value);
    partial void OnInspectionReportChanged(McpInspectionReportDto? value) => OnPropertyChanged(nameof(HasInspectionReport));
    partial void OnTestResultChanged(McpTestConnectionResultDto? value) => OnPropertyChanged(nameof(HasTestResult));

    public McpViewModel(IMcpApi apiClient)
    {
        _apiClient = apiClient ?? throw new ArgumentNullException(nameof(apiClient));
        PropertyChanged += (_, args) =>
        {
            if (args.PropertyName == nameof(StatusMessage))
            {
                OnPropertyChanged(nameof(HasStatusMessage));
            }
        };
        Servers.CollectionChanged += (_, _) => OnPropertyChanged(nameof(HasNoServers));
        AdvertisedTools.CollectionChanged += (_, _) => OnPropertyChanged(nameof(HasNoAdvertisedTools));
        VaultSecrets.CollectionChanged += (_, _) => OnPropertyChanged(nameof(HasNoVaultSecrets));
    }

    [RelayCommand]
    public async Task RefreshAllAsync()
    {
        await LoadServersAsync();
        await LoadVaultSecretsAsync();
    }

    [RelayCommand]
    public Task LoadServersAsync() => RunBusyAsync(
        "Loading MCP servers...",
        async () =>
        {
            var list = await _apiClient.ListMcpServersAsync();
            Servers.ReplaceAll(list);
            if (SelectedServer != null)
            {
                SelectServer(Servers.FirstOrDefault(s => s.Config.Id == SelectedServer.Config.Id));
            }
            StatusMessage = $"Loaded {Servers.Count} MCP servers.";
        },
        ex => $"Failed to load MCP servers: {ex.Message}");

    [RelayCommand]
    public Task LoadVaultSecretsAsync() => RunBusyAsync(
        "Loading encrypted vault secrets...",
        async () =>
        {
            var secrets = await _apiClient.ListMcpVaultSecretsAsync();
            VaultSecrets.ReplaceAll(secrets);
            StatusMessage = $"Loaded {VaultSecrets.Count} vault secrets.";
        },
        ex => $"Failed to load vault secrets: {ex.Message}");

    public void SelectServer(McpServerRecordDto? server)
    {
        if (ReferenceEquals(SelectedServer, server))
        {
            SyncSelectedServerDetails(server);
        }
        else
        {
            SelectedServer = server;
        }
    }

    private void SyncSelectedServerDetails(McpServerRecordDto? server)
    {
        AdvertisedTools.ReplaceAll(server?.AdvertisedTools);
        PingLatencyText = server?.PingLatencyMs is { } latency ? $"{latency:F1} ms" : string.Empty;
        OnPropertyChanged(nameof(HasSelectedServer));
        OnPropertyChanged(nameof(NoSelectedServer));
        OnPropertyChanged(nameof(HasNoAdvertisedTools));
    }

    [RelayCommand]
    public Task ApproveServerAsync(string? serverId) => ExecuteServerRecordActionAsync(
        serverId,
        id => $"Approving server '{id}'...",
        id => _apiClient.ApproveMcpServerAsync(id),
        (id, _) => $"Server '{id}' approved by operator.",
        "Approval");

    [RelayCommand]
    public Task ConnectServerAsync(string? serverId) => ExecuteServerRecordActionAsync(
        serverId,
        id => $"Connecting to server '{id}'...",
        id => _apiClient.ConnectMcpServerAsync(id),
        (id, updated) => $"Connected to '{id}'. {updated.AdvertisedTools.Count} tools registered.",
        "Connect");

    [RelayCommand]
    public Task DisconnectServerAsync(string? serverId) => ExecuteServerRecordActionAsync(
        serverId,
        id => $"Disconnecting server '{id}'...",
        id => _apiClient.DisconnectMcpServerAsync(id),
        (id, _) => $"Disconnected server '{id}'.",
        "Disconnect");

    private Task ExecuteServerRecordActionAsync(
        string? serverId,
        Func<string, string> busyLabel,
        Func<string, Task<McpServerRecordDto>> action,
        Func<string, McpServerRecordDto, string> doneLabel,
        string actionName)
    {
        var id = serverId ?? SelectedServer?.Config.Id;
        if (string.IsNullOrWhiteSpace(id))
        {
            return Task.CompletedTask;
        }

        return RunBusyAsync(
            busyLabel(id),
            async () =>
            {
                var updated = await action(id);
                UpsertServer(updated);
                StatusMessage = doneLabel(id, updated);
            },
            ex => $"{actionName} failed: {ex.Message}");
    }

    [RelayCommand]
    public Task PingServerAsync(string? serverId)
    {
        var id = serverId ?? SelectedServer?.Config.Id;
        if (string.IsNullOrWhiteSpace(id))
        {
            return Task.CompletedTask;
        }

        return RunBusyAsync(
            $"Pinging server '{id}'...",
            async () =>
            {
                var resp = await _apiClient.PingMcpServerAsync(id);
                PingLatencyText = $"{resp.LatencyMs:F1} ms";
                StatusMessage = $"Ping reply from '{id}' in {resp.LatencyMs:F1} ms.";
            },
            ex =>
            {
                PingLatencyText = "Error";
                return $"Ping failed: {ex.Message}";
            });
    }

    [RelayCommand]
    public Task DeleteServerAsync(string? serverId)
    {
        var id = serverId ?? SelectedServer?.Config.Id;
        if (string.IsNullOrWhiteSpace(id))
        {
            return Task.CompletedTask;
        }

        return RunBusyAsync(
            $"Deleting server '{id}'...",
            async () =>
            {
                if (!await _apiClient.DeleteMcpServerAsync(id))
                {
                    return;
                }

                var existing = Servers.FirstOrDefault(s => s.Config.Id == id);
                if (existing != null)
                {
                    Servers.Remove(existing);
                }
                if (SelectedServer?.Config.Id == id)
                {
                    SelectServer(null);
                }
                StatusMessage = $"Deleted server '{id}'.";
            },
            ex => $"Delete failed: {ex.Message}");
    }

    private McpServerCreateRequestDto BuildCreateRequest()
    {
        var args = string.IsNullOrWhiteSpace(NewServerArgs)
            ? new List<string>()
            : NewServerArgs.Split(' ', StringSplitOptions.RemoveEmptyEntries).ToList();

        var env = ParseKeyValueLines(NewServerEnv, '=');
        var headers = ParseKeyValueLines(NewServerHeaders, ':', '=');
        var transport = string.IsNullOrWhiteSpace(NewServerTransport) ? "stdio" : NewServerTransport.Trim().ToLowerInvariant();

        return new McpServerCreateRequestDto
        {
            Id = NewServerId.Trim().ToLowerInvariant(),
            Name = string.IsNullOrWhiteSpace(NewServerName) ? NewServerId.Trim() : NewServerName.Trim(),
            Description = NewServerDescription.Trim(),
            Transport = transport,
            Command = IsRemoteTransport ? string.Empty : NewServerCommand.Trim(),
            Args = IsRemoteTransport ? new List<string>() : args,
            Env = IsRemoteTransport ? new Dictionary<string, string>() : env,
            WorkingDir = IsRemoteTransport || string.IsNullOrWhiteSpace(NewServerWorkingDir) ? null : NewServerWorkingDir.Trim(),
            Url = IsRemoteTransport ? NewServerUrl.Trim() : null,
            Headers = IsRemoteTransport ? headers : new Dictionary<string, string>(),
        };
    }

    private static Dictionary<string, string> ParseKeyValueLines(string? raw, params char[] separators)
    {
        var result = new Dictionary<string, string>();
        if (string.IsNullOrWhiteSpace(raw))
        {
            return result;
        }

        var lines = raw.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);
        foreach (var line in lines)
        {
            var idx = -1;
            foreach (var sep in separators)
            {
                var candidate = line.IndexOf(sep);
                if (candidate > 0 && (idx < 0 || candidate < idx))
                {
                    idx = candidate;
                }
            }

            if (idx > 0)
            {
                result[line[..idx].Trim()] = line[(idx + 1)..].Trim();
            }
        }
        return result;
    }

    private bool HasValidTarget()
        => IsRemoteTransport ? !string.IsNullOrWhiteSpace(NewServerUrl) : !string.IsNullOrWhiteSpace(NewServerCommand);

    [RelayCommand]
    public async Task InspectNewServerAsync()
    {
        if (!HasValidTarget())
        {
            StatusMessage = IsRemoteTransport
                ? "Please specify a remote MCP URL to inspect."
                : "Please specify an executable command to inspect.";
            return;
        }

        IsOnboardInspecting = true;
        StatusMessage = "Inspecting manifest for security risks...";
        try
        {
            InspectionReport = await _apiClient.InspectMcpManifestAsync(BuildCreateRequest());
            StatusMessage = InspectionReport.IsValid
                ? $"Manifest inspected safely. Fingerprint: {InspectionReport.Fingerprint[..8]}... (Risk: {InspectionReport.RiskLevel})"
                : $"Security warnings detected ({InspectionReport.Warnings.Count}). Review required.";
        }
        catch (Exception ex)
        {
            StatusMessage = $"Inspection error: {ex.Message}";
        }
        finally
        {
            IsOnboardInspecting = false;
        }
    }

    [RelayCommand]
    public async Task TestNewServerConnectionAsync()
    {
        if (!HasValidTarget())
        {
            StatusMessage = IsRemoteTransport
                ? "Please specify a remote MCP URL to test."
                : "Please specify an executable command to test.";
            return;
        }

        IsOnboardTesting = true;
        StatusMessage = "Performing safe non-executing handshake probe...";
        try
        {
            TestResult = await _apiClient.TestMcpConnectionAsync(BuildCreateRequest());
            StatusMessage = TestResult.Success
                ? $"Probe succeeded ({TestResult.LatencyMs}ms). Discovered {TestResult.DiscoveredToolsCount} tools. Process terminated."
                : $"Connection probe failed: {TestResult.ErrorMessage}";
        }
        catch (Exception ex)
        {
            StatusMessage = $"Probe failed: {ex.Message}";
        }
        finally
        {
            IsOnboardTesting = false;
        }
    }

    [RelayCommand]
    public async Task ApproveAndRegisterAsync()
    {
        if (string.IsNullOrWhiteSpace(NewServerId) || !HasValidTarget())
        {
            StatusMessage = IsRemoteTransport ? "Server ID and URL are required." : "Server ID and Command are required.";
            return;
        }

        try
        {
            StatusMessage = "Registering MCP server...";
            var registered = await _apiClient.RegisterMcpServerAsync(BuildCreateRequest());

            StatusMessage = "Binding cryptographic approval fingerprint...";
            var approved = await _apiClient.ApproveMcpManifestAsync(new McpOnboardApproveRequestDto
            {
                ServerId = registered.Config.Id,
                Fingerprint = registered.Fingerprint,
                Operator = "operator"
            });

            ClearNewServerForm();
            await LoadServersAsync();
            StatusMessage = $"Server '{approved.Config.Name}' registered & approved with fingerprint {approved.Fingerprint[..8]}...";
        }
        catch (Exception ex)
        {
            StatusMessage = $"Registration failed: {ex.Message}";
        }
    }

    [RelayCommand]
    public Task RegisterServerAsync()
    {
        if (string.IsNullOrWhiteSpace(NewServerId) || !HasValidTarget())
        {
            StatusMessage = IsRemoteTransport ? "Server ID and URL are required." : "Server ID and Command are required.";
            return Task.CompletedTask;
        }

        return RunBusyAsync(
            $"Registering server '{NewServerId}'...",
            async () =>
            {
                var created = await _apiClient.RegisterMcpServerAsync(BuildCreateRequest());
                Servers.Add(created);
                SelectServer(created);
                ClearNewServerForm();
                StatusMessage = $"Registered server '{created.Config.Id}' (requires operator approval).";
            },
            ex => $"Registration error: {ex.Message}");
    }

    private void ClearNewServerForm()
    {
        NewServerId = string.Empty;
        NewServerName = string.Empty;
        NewServerDescription = string.Empty;
        NewServerTransport = "stdio";
        NewServerCommand = string.Empty;
        NewServerArgs = string.Empty;
        NewServerEnv = string.Empty;
        NewServerWorkingDir = string.Empty;
        NewServerUrl = string.Empty;
        NewServerHeaders = string.Empty;
        InspectionReport = null;
        TestResult = null;
    }

    [RelayCommand]
    public Task SaveSecretAsync()
    {
        if (string.IsNullOrWhiteSpace(NewSecretKey) || string.IsNullOrWhiteSpace(NewSecretValue))
        {
            StatusMessage = "Secret Key and Value are required.";
            return Task.CompletedTask;
        }

        return RunBusyAsync(
            $"Encrypting and saving secret '{NewSecretKey}'...",
            async () =>
            {
                var summary = await _apiClient.WriteMcpVaultSecretAsync(new McpVaultWriteRequestDto
                {
                    Key = NewSecretKey.Trim(),
                    SecretValue = NewSecretValue,
                    Description = NewSecretDescription.Trim(),
                });

                var existing = VaultSecrets.FirstOrDefault(v => v.Key == summary.Key);
                if (existing != null)
                {
                    VaultSecrets[VaultSecrets.IndexOf(existing)] = summary;
                }
                else
                {
                    VaultSecrets.Add(summary);
                }

                NewSecretKey = string.Empty;
                NewSecretValue = string.Empty;
                NewSecretDescription = string.Empty;
                StatusMessage = $"Secret '{summary.Key}' encrypted and saved in local vault.";
            },
            ex => $"Failed to save secret: {ex.Message}");
    }

    [RelayCommand]
    public Task DeleteSecretAsync(string? key)
    {
        var targetKey = key ?? SelectedSecret?.Key;
        if (string.IsNullOrWhiteSpace(targetKey))
        {
            return Task.CompletedTask;
        }

        return RunBusyAsync(
            $"Deleting vault secret '{targetKey}'...",
            async () =>
            {
                if (!await _apiClient.DeleteMcpVaultSecretAsync(targetKey))
                {
                    return;
                }

                var existing = VaultSecrets.FirstOrDefault(v => v.Key == targetKey);
                if (existing != null)
                {
                    VaultSecrets.Remove(existing);
                }
                if (SelectedSecret?.Key == targetKey)
                {
                    SelectedSecret = null;
                }
                StatusMessage = $"Deleted vault secret '{targetKey}'.";
            },
            ex => $"Failed to delete secret: {ex.Message}");
    }

    private void UpsertServer(McpServerRecordDto record)
    {
        var existing = Servers.FirstOrDefault(s => s.Config.Id == record.Config.Id);
        if (existing != null)
        {
            Servers[Servers.IndexOf(existing)] = record;
        }
        else
        {
            Servers.Add(record);
        }

        if (SelectedServer?.Config.Id == record.Config.Id)
        {
            SelectServer(record);
        }
    }
}
