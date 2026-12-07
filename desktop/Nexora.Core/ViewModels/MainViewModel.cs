using System;
using System.Collections.ObjectModel;
using System.ComponentModel;
using System.Linq;
using System.Threading.Tasks;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Nexora.Desktop.Models;
using Nexora.Desktop.Services;
using TaskStatus = Nexora.Desktop.Models.TaskStatus;

namespace Nexora.Desktop.ViewModels;

public partial class MainViewModel : ObservableObject, IDisposable
{
    private readonly ITaskApi _taskApi;
    private readonly IBackendSupervisor _supervisor;
    private readonly IUiPreferencesService? _preferences;

    public WorkspaceNavigationState Navigation { get; } = new();
    public BackendStatusViewModel BackendStatus { get; }

    public TaskComposerViewModel Composer { get; }
    public TaskDetailViewModel TaskDetail { get; }
    public ApprovalDialogViewModel ApprovalDialog { get; }
    public ChatViewModel Chat { get; }
    public SkillsViewModel Skills { get; }
    public McpViewModel Mcp { get; }
    public GeneratedToolsViewModel GeneratedTools { get; }
    public RagAndCacheViewModel RagAndCache { get; }
    public ModelsViewModel Models { get; }

    // Delegated backend health / model status surface
    public bool IsBackendOnline => BackendStatus.IsBackendOnline;
    public bool IsModelEngineReady => BackendStatus.IsModelEngineReady;
    public bool IsModelAvailable => BackendStatus.IsModelAvailable;
    public string StatusBadgeState => BackendStatus.StatusBadgeState;
    public string HeaderModelStatus => BackendStatus.HeaderModelStatus;
    public string ActiveModel => BackendStatus.ActiveModel;
    public string SelectedModel
    {
        get => BackendStatus.SelectedModel;
        set => BackendStatus.SelectedModel = value;
    }
    public ObservableCollection<string> InstalledModels => BackendStatus.InstalledModels;
    public string LogsText => BackendStatus.LogsText;
    public string LogFilePath => BackendStatus.LogFilePath;
    public bool IsLoadingLogs => BackendStatus.IsLoadingLogs;
    public string StatusMessage
    {
        get => BackendStatus.StatusMessage;
        private set => BackendStatus.StatusMessage = value;
    }

    // Delegated navigation / tab surface
    public bool IsChatViewVisible => Navigation.IsChatViewVisible;
    public bool IsChatHistoryOpen
    {
        get => Navigation.IsChatHistoryOpen;
        set => Navigation.IsChatHistoryOpen = value;
    }
    public bool IsChatHistoryVisible => Navigation.IsChatHistoryVisible;
    public bool IsModelsViewVisible => Navigation.IsModelsViewVisible;
    public bool IsModelsInstalledTab => Navigation.IsModelsInstalledTab;
    public bool IsModelsDownloadTab => Navigation.IsModelsDownloadTab;
    public bool IsTasksViewVisible => Navigation.IsTasksViewVisible;
    public bool IsSkillsViewVisible => Navigation.IsSkillsViewVisible;
    public bool IsSkillsInstalledTab => Navigation.IsSkillsInstalledTab;
    public bool IsSkillsDiscoveryTab => Navigation.IsSkillsDiscoveryTab;
    public bool IsMcpViewVisible => Navigation.IsMcpViewVisible;
    public bool IsMcpServersTab => Navigation.IsMcpServersTab;
    public bool IsMcpAddTab => Navigation.IsMcpAddTab;
    public bool IsMcpVaultTab => Navigation.IsMcpVaultTab;
    public bool IsGeneratedToolsViewVisible => Navigation.IsGeneratedToolsViewVisible;
    public bool IsToolsCatalogTab => Navigation.IsToolsCatalogTab;
    public bool IsToolsSynthesisTab => Navigation.IsToolsSynthesisTab;
    public bool IsToolsPermissionsTab => Navigation.IsToolsPermissionsTab;
    public bool IsToolsHistoryTab => Navigation.IsToolsHistoryTab;
    public bool IsSettingsViewVisible => Navigation.IsSettingsViewVisible;

    public string CurrentHeaderTitle => Navigation.ActiveSection switch
    {
        WorkspaceSection.Tasks => "Tasks",
        WorkspaceSection.Mcp => "MCP",
        WorkspaceSection.GeneratedTools => "Tools",
        WorkspaceSection.Skills => "Skills",
        WorkspaceSection.Models => "Models",
        WorkspaceSection.Settings => "Settings",
        _ => !string.IsNullOrWhiteSpace(Chat.CurrentConversation?.Title)
            ? Chat.CurrentConversation!.Title
            : "New conversation"
    };

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsThemeSystem))]
    [NotifyPropertyChangedFor(nameof(IsThemeLight))]
    [NotifyPropertyChangedFor(nameof(IsThemeDark))]
    private AppThemeMode _currentThemeMode = AppThemeMode.SystemDefault;

    public bool IsThemeSystem => CurrentThemeMode == AppThemeMode.SystemDefault;
    public bool IsThemeLight => CurrentThemeMode == AppThemeMode.Light;
    public bool IsThemeDark => CurrentThemeMode == AppThemeMode.Dark;

    public event Action<AppThemeMode>? ThemeChanged;

    [ObservableProperty]
    private string _taskHistorySearchQuery = string.Empty;

    public ObservableCollection<AgentTask> RecentTasks { get; } = new();
    public ObservableCollection<AgentTask> FilteredRecentTasks { get; } = new();
    public int TotalTasksCount => RecentTasks.Count;
    public bool HasNoFilteredTasks => FilteredRecentTasks.Count == 0;

    partial void OnTaskHistorySearchQueryChanged(string value) => ApplyTaskHistoryFilter();

    partial void OnCurrentThemeModeChanged(AppThemeMode value)
    {
        _preferences?.SaveThemeMode(value);
        ThemeChanged?.Invoke(value);
    }

    public MainViewModel(
        INexoraApiClient apiClient,
        IBackendSupervisor supervisor,
        TaskComposerViewModel composer,
        TaskDetailViewModel taskDetail,
        ApprovalDialogViewModel approvalDialog,
        ChatViewModel? chat = null,
        SkillsViewModel? skills = null,
        McpViewModel? mcp = null,
        GeneratedToolsViewModel? generatedTools = null,
        RagAndCacheViewModel? ragAndCache = null,
        ModelsViewModel? models = null,
        IUiPreferencesService? preferences = null)
    {
        ArgumentNullException.ThrowIfNull(apiClient);
        _taskApi = apiClient;
        _supervisor = supervisor ?? throw new ArgumentNullException(nameof(supervisor));
        _preferences = preferences;
        if (_preferences != null)
        {
            _currentThemeMode = _preferences.LoadThemeMode();
        }

        BackendStatus = new BackendStatusViewModel(apiClient, apiClient);
        Composer = composer ?? throw new ArgumentNullException(nameof(composer));
        TaskDetail = taskDetail ?? throw new ArgumentNullException(nameof(taskDetail));
        ApprovalDialog = approvalDialog ?? throw new ArgumentNullException(nameof(approvalDialog));
        Chat = chat ?? new ChatViewModel(apiClient);
        Skills = skills ?? new SkillsViewModel(apiClient);
        Mcp = mcp ?? new McpViewModel(apiClient);
        GeneratedTools = generatedTools ?? new GeneratedToolsViewModel(apiClient);
        RagAndCache = ragAndCache ?? new RagAndCacheViewModel(apiClient);
        Models = models ?? new ModelsViewModel(apiClient);

        WireEvents();
    }

    private void WireEvents()
    {
        Navigation.PropertyChanged += OnNavigationPropertyChanged;
        BackendStatus.PropertyChanged += OnBackendStatusPropertyChanged;
        BackendStatus.ModelActivated += async modelName =>
        {
            Models.ActiveModel = modelName;
            await Models.LoadLocalModelsAsync();
            await Composer.LoadProfilesAsync();
        };

        Composer.TaskCreated += OnTaskCreated;
        ApprovalDialog.DecisionCompleted += OnApprovalDecided;
        Chat.WorkItemNavigationRequested += OnWorkItemNavigationRequested;
        Chat.WorkItemConfirmed += OnWorkItemConfirmed;
        Chat.TurnCompleted += async () => await RefreshStatusAsync();
        Chat.PropertyChanged += (_, args) =>
        {
            if (args.PropertyName == nameof(ChatViewModel.CurrentConversation))
            {
                OnPropertyChanged(nameof(CurrentHeaderTitle));
            }
        };
        Models.InventoryChanged += async () => await RefreshStatusAsync();
    }

    private void OnNavigationPropertyChanged(object? sender, PropertyChangedEventArgs e)
    {
        if (!string.IsNullOrEmpty(e.PropertyName))
        {
            OnPropertyChanged(e.PropertyName);
        }
        if (e.PropertyName == nameof(WorkspaceNavigationState.ActiveSection))
        {
            OnPropertyChanged(nameof(CurrentHeaderTitle));
        }
    }

    private void OnBackendStatusPropertyChanged(object? sender, PropertyChangedEventArgs e)
    {
        if (!string.IsNullOrEmpty(e.PropertyName))
        {
            OnPropertyChanged(e.PropertyName);
        }
    }

    [RelayCommand]
    public void SetTheme(string mode)
    {
        CurrentThemeMode = mode?.ToLowerInvariant() switch
        {
            "light" => AppThemeMode.Light,
            "dark" => AppThemeMode.Dark,
            _ => AppThemeMode.SystemDefault
        };
    }

    [RelayCommand]
    public void ToggleLightDarkTheme()
    {
        CurrentThemeMode = CurrentThemeMode == AppThemeMode.Dark
            ? AppThemeMode.Light
            : AppThemeMode.Dark;
    }

    [RelayCommand]
    public void ToggleChatHistory() => Navigation.IsChatHistoryOpen = !Navigation.IsChatHistoryOpen;

    [RelayCommand]
    public async Task NewChatAsync()
    {
        ShowChatView();
        await Chat.NewConversationAsync();
    }

    [RelayCommand]
    public void ShowSettingsView()
    {
        Navigation.ActiveSection = WorkspaceSection.Settings;
        _ = LoadLogsAsync();
        _ = RagAndCache.LoadKnowledgeAndCacheAsync();
    }

    [RelayCommand]
    public Task LoadLogsAsync() => BackendStatus.LoadLogsAsync();

    [RelayCommand]
    public Task TriggerEmergencyStopAsync(string? reason = null)
        => BackendStatus.TriggerEmergencyStopAsync(reason);

    [RelayCommand] public void ShowMcpServersTab() => Navigation.ActiveMcpTab = McpTab.Servers;
    [RelayCommand] public void ShowMcpAddTab() => Navigation.ActiveMcpTab = McpTab.Add;
    [RelayCommand] public void ShowMcpVaultTab() => Navigation.ActiveMcpTab = McpTab.Vault;

    [RelayCommand] public void ShowToolsCatalog() => Navigation.ActiveToolsTab = ToolsTab.Catalog;
    [RelayCommand] public void ShowToolsSynthesis() => Navigation.ActiveToolsTab = ToolsTab.Synthesis;
    [RelayCommand] public void ShowToolsPermissions() => Navigation.ActiveToolsTab = ToolsTab.Permissions;
    [RelayCommand]
    public void ShowToolsHistory()
    {
        Navigation.ActiveToolsTab = ToolsTab.History;
        _ = GeneratedTools.LoadMarketplaceAsync();
    }

    [RelayCommand] public void ShowSkillsInstalled() => Navigation.ActiveSkillsTab = SkillsTab.Installed;
    [RelayCommand] public void ShowSkillsDiscovery() => Navigation.ActiveSkillsTab = SkillsTab.Discovery;

    [RelayCommand]
    public void ShowChatView()
    {
        Navigation.ActiveSection = WorkspaceSection.Chat;
        if (Chat.CurrentConversation != null)
        {
            _ = Chat.SelectConversationAsync(Chat.CurrentConversation);
        }
    }

    [RelayCommand]
    public void ShowModelsView()
    {
        Navigation.ActiveSection = WorkspaceSection.Models;
        if (IsBackendOnline)
        {
            _ = RefreshStatusAsync();
        }
    }

    [RelayCommand] public void ShowModelsInstalledTab() => Navigation.ActiveModelsTab = ModelsTab.Installed;
    [RelayCommand] public void ShowModelsDownloadTab() => Navigation.ActiveModelsTab = ModelsTab.Download;

    [RelayCommand]
    public void ShowTasksView()
    {
        Navigation.ActiveSection = WorkspaceSection.Tasks;
        _ = LoadRecentTasksAsync();
    }

    [RelayCommand] public void ShowSkillsView() => Navigation.ActiveSection = WorkspaceSection.Skills;
    [RelayCommand] public void ShowMcpView() => Navigation.ActiveSection = WorkspaceSection.Mcp;

    [RelayCommand]
    public void ShowGeneratedToolsView()
    {
        Navigation.ActiveSection = WorkspaceSection.GeneratedTools;
        _ = GeneratedTools.LoadAllAsync();
    }

    public async Task InitializeAsync(string repoRoot)
    {
        StatusMessage = "Connecting to NEXORA backend...";
        try
        {
            BackendStatus.IsBackendOnline = await _supervisor.EnsureBackendRunningAsync(repoRoot);
            if (!IsBackendOnline)
            {
                StatusMessage = "Backend unreachable.";
                return;
            }

            StatusMessage = "Backend connected. Scanning local GGUF models...";
            await RefreshStatusAsync();
            await Models.LoadLocalModelsAsync();
            await Models.RefreshDownloadsAsync();
            await Chat.LoadConversationsAsync();
            await Composer.LoadProfilesAsync();
            await LoadRecentTasksAsync();
            await Skills.LoadInstalledSkillsAsync();
            await Mcp.LoadServersAsync();
            await Mcp.LoadVaultSecretsAsync();
            await GeneratedTools.LoadAllAsync();
            await RagAndCache.LoadAllAsync();
            StatusMessage = IsModelAvailable
                ? $"Ready · {ActiveModel}"
                : "No local model installed";
        }
        catch (Exception ex)
        {
            StatusMessage = $"Initialization error: {ex.Message}";
        }
    }

    [RelayCommand]
    public Task RefreshStatusAsync() => BackendStatus.RefreshStatusAsync(Models, Composer);

    [RelayCommand]
    public async Task LoadRecentTasksAsync()
    {
        try
        {
            RecentTasks.ReplaceAll(await _taskApi.ListTasksAsync());
            ApplyTaskHistoryFilter();
        }
        catch
        {
            // Ignore background load error
        }
    }

    [RelayCommand]
    public async Task OpenTaskFromHistoryAsync(AgentTask? task)
    {
        if (task == null)
        {
            return;
        }

        ShowTasksView();
        try
        {
            var fresh = await _taskApi.GetTaskAsync(task.TaskId);
            TaskDetail.LoadTask(fresh);
            if (fresh.Status == TaskStatus.WAITING_APPROVAL && fresh.PendingApproval != null)
            {
                ApprovalDialog.SetApproval(fresh.PendingApproval);
            }
        }
        catch
        {
            TaskDetail.LoadTask(task);
        }
    }

    private void ApplyTaskHistoryFilter()
    {
        var query = TaskHistorySearchQuery?.Trim() ?? string.Empty;
        FilteredRecentTasks.ReplaceAll(RecentTasks.Where(t =>
            string.IsNullOrEmpty(query)
            || t.TaskId.Contains(query, StringComparison.OrdinalIgnoreCase)
            || t.Prompt.Contains(query, StringComparison.OrdinalIgnoreCase)
            || t.Status.ToString().Contains(query, StringComparison.OrdinalIgnoreCase)
            || (t.Routing?.ProfileId?.Contains(query, StringComparison.OrdinalIgnoreCase) ?? false)));
        OnPropertyChanged(nameof(TotalTasksCount));
        OnPropertyChanged(nameof(HasNoFilteredTasks));
    }

    private void OnTaskCreated(AgentTask task)
    {
        RecentTasks.Insert(0, task);
        ApplyTaskHistoryFilter();
        TaskDetail.LoadTask(task);
    }

    private void OnApprovalDecided(AgentTask task) => TaskDetail.LoadTask(task);

    private async void OnWorkItemConfirmed(ConversationWorkItem item)
    {
        if (item.Intent != WorkItemIntent.McpOnboard)
        {
            return;
        }

        try
        {
            await Mcp.RefreshAllAsync();
        }
        catch
        {
            // Ignore refresh error on confirmation navigation
        }

        if (string.IsNullOrEmpty(item.TargetId))
        {
            ShowMcpView();
            ShowMcpAddTab();
            return;
        }

        var match = Mcp.Servers.FirstOrDefault(
            s => string.Equals(s.Config.Id, item.TargetId, StringComparison.OrdinalIgnoreCase));
        if (match != null)
        {
            Mcp.SelectServer(match);
        }
    }

    private async void OnWorkItemNavigationRequested(ConversationWorkItem item)
    {
        switch (item.Intent)
        {
            case WorkItemIntent.Task:
            case WorkItemIntent.Research:
                ShowTasksView();
                if (!string.IsNullOrEmpty(item.TargetId))
                {
                    await LoadLinkedTaskAsync(item.TargetId);
                }
                else if (!string.IsNullOrWhiteSpace(item.Summary))
                {
                    Composer.Prompt = item.Summary;
                }
                break;

            case WorkItemIntent.SkillImport:
                ShowSkillsView();
                if (string.IsNullOrWhiteSpace(Skills.SearchQuery) && !string.IsNullOrWhiteSpace(item.Summary))
                {
                    Skills.SearchQuery = item.Summary;
                }
                break;

            case WorkItemIntent.McpOnboard:
                ShowMcpView();
                await Mcp.RefreshAllAsync();
                if (!string.IsNullOrEmpty(item.TargetId))
                {
                    var match = Mcp.Servers.FirstOrDefault(
                        s => string.Equals(s.Config.Id, item.TargetId, StringComparison.OrdinalIgnoreCase));
                    if (match != null)
                    {
                        Mcp.SelectServer(match);
                    }
                    ShowMcpServersTab();
                }
                else
                {
                    ShowMcpAddTab();
                }
                break;

            case WorkItemIntent.DesktopVision:
            case WorkItemIntent.Schedule:
            default:
                ShowTasksView();
                if (string.IsNullOrWhiteSpace(Composer.Prompt) && !string.IsNullOrWhiteSpace(item.Summary))
                {
                    Composer.Prompt = item.Summary;
                }
                break;
        }
    }

    private async Task LoadLinkedTaskAsync(string taskId)
    {
        try
        {
            var task = await _taskApi.GetTaskAsync(taskId);
            if (task == null)
            {
                return;
            }

            TaskDetail.LoadTask(task);
            if (task.Status == TaskStatus.WAITING_APPROVAL && task.PendingApproval != null)
            {
                ApprovalDialog.SetApproval(task.PendingApproval);
            }
            await LoadRecentTasksAsync();
        }
        catch
        {
            // Ignore lookup error if task is pending or not created yet
        }
    }

    public void Dispose()
    {
        Chat.Dispose();
        Models.Dispose();
        GC.SuppressFinalize(this);
    }
}
