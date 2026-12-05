using System;
using System.Collections.ObjectModel;
using System.Threading.Tasks;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Nexora.Desktop.Models;
using Nexora.Desktop.Services;

namespace Nexora.Desktop.ViewModels;

public partial class MainViewModel : ObservableObject
{
    private readonly INexoraApiClient _apiClient;
    private readonly IBackendSupervisor _supervisor;
    private readonly IUiPreferencesService? _preferences;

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

    public string StatusBadgeState => !IsBackendOnline
        ? "ERROR"
        : (IsModelAvailable ? "HEALTHY" : "WAITING_APPROVAL");

    public string HeaderModelStatus => !IsBackendOnline
        ? "Backend offline"
        : (IsModelAvailable && !string.IsNullOrWhiteSpace(ActiveModel) && ActiveModel != "None"
            ? ActiveModel
            : "No local model");

    public string CurrentHeaderTitle
    {
        get
        {
            if (IsTasksViewVisible) return "Tasks";
            if (IsMcpViewVisible) return "MCP";
            if (IsGeneratedToolsViewVisible) return "Tools";
            if (IsSkillsViewVisible) return "Skills";
            if (IsModelsViewVisible) return "Models";
            if (IsSettingsViewVisible) return "Settings";
            return !string.IsNullOrWhiteSpace(Chat.CurrentConversation?.Title)
                ? Chat.CurrentConversation!.Title
                : "New conversation";
        }
    }

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsChatHistoryVisible))]
    private bool _isChatViewVisible = true;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsChatHistoryVisible))]
    private bool _isChatHistoryOpen = true;

    public bool IsChatHistoryVisible => IsChatViewVisible && IsChatHistoryOpen;

    [ObservableProperty]
    private bool _isModelsViewVisible;

    [ObservableProperty]
    private bool _isModelsInstalledTab = true;

    [ObservableProperty]
    private bool _isModelsDownloadTab;

    [ObservableProperty]
    private bool _isTasksViewVisible;

    [ObservableProperty]
    private bool _isTaskHistoryViewVisible;

    [ObservableProperty]
    private string _taskHistorySearchQuery = string.Empty;

    partial void OnTaskHistorySearchQueryChanged(string value) => ApplyTaskHistoryFilter();

    [ObservableProperty]
    private bool _isSkillsViewVisible;

    [ObservableProperty]
    private bool _isSkillsInstalledTab = true;

    [ObservableProperty]
    private bool _isSkillsDiscoveryTab;

    [ObservableProperty]
    private bool _isMcpViewVisible;

    [ObservableProperty]
    private bool _isMcpServersTab = true;

    [ObservableProperty]
    private bool _isMcpAddTab;

    [ObservableProperty]
    private bool _isMcpVaultTab;

    [ObservableProperty]
    private bool _isGeneratedToolsViewVisible;

    [ObservableProperty]
    private bool _isToolsCatalogTab = true;

    [ObservableProperty]
    private bool _isToolsSynthesisTab;

    [ObservableProperty]
    private bool _isToolsPermissionsTab;

    [ObservableProperty]
    private bool _isToolsHistoryTab;

    [ObservableProperty]
    private bool _isMemoryViewVisible;

    [ObservableProperty]
    private bool _isDesktopVisionViewVisible;

    [ObservableProperty]
    private bool _isSchedulerViewVisible;

    [ObservableProperty]
    private bool _isSettingsViewVisible;

    [ObservableProperty]
    private string _logsText = "Open Settings or click Refresh to load backend logs.";

    [ObservableProperty]
    private string _logFilePath = string.Empty;

    [ObservableProperty]
    private bool _isLoadingLogs;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HeaderModelStatus))]
    private string _activeModel = "None";

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsThemeSystem))]
    [NotifyPropertyChangedFor(nameof(IsThemeLight))]
    [NotifyPropertyChangedFor(nameof(IsThemeDark))]
    private AppThemeMode _currentThemeMode = AppThemeMode.SystemDefault;

    public bool IsThemeSystem => CurrentThemeMode == AppThemeMode.SystemDefault;
    public bool IsThemeLight => CurrentThemeMode == AppThemeMode.Light;
    public bool IsThemeDark => CurrentThemeMode == AppThemeMode.Dark;

    public event Action<AppThemeMode>? ThemeChanged;

    partial void OnCurrentThemeModeChanged(AppThemeMode value)
    {
        _preferences?.SaveThemeMode(value);
        ThemeChanged?.Invoke(value);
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

    [ObservableProperty]
    private string _selectedModel = string.Empty;

    public ObservableCollection<string> InstalledModels { get; } = new();

    private bool _isSyncingModel;

    [ObservableProperty]
    private string _statusMessage = "Initializing...";

    public TaskComposerViewModel Composer { get; }
    public TaskDetailViewModel TaskDetail { get; }
    public ApprovalDialogViewModel ApprovalDialog { get; }
    public ChatViewModel Chat { get; }
    public SkillsViewModel Skills { get; }
    public McpViewModel Mcp { get; }
    public GeneratedToolsViewModel GeneratedTools { get; }
    public MemoryViewModel Memory { get; }
    public DesktopVisionViewModel DesktopVision { get; }
    public SchedulerViewModel Scheduler { get; }
    public ModelsViewModel Models { get; }

    public ObservableCollection<AgentTask> RecentTasks { get; } = new();
    public ObservableCollection<AgentTask> FilteredRecentTasks { get; } = new();
    public int TotalTasksCount => RecentTasks.Count;
    public bool HasNoFilteredTasks => FilteredRecentTasks.Count == 0;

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
        MemoryViewModel? memory = null,
        DesktopVisionViewModel? desktopVision = null,
        SchedulerViewModel? scheduler = null,
        ModelsViewModel? models = null,
        IUiPreferencesService? preferences = null)
    {
        _apiClient = apiClient ?? throw new ArgumentNullException(nameof(apiClient));
        _supervisor = supervisor ?? throw new ArgumentNullException(nameof(supervisor));
        _preferences = preferences;
        if (_preferences != null)
        {
            _currentThemeMode = _preferences.LoadThemeMode();
        }
        Composer = composer ?? throw new ArgumentNullException(nameof(composer));
        TaskDetail = taskDetail ?? throw new ArgumentNullException(nameof(taskDetail));
        ApprovalDialog = approvalDialog ?? throw new ArgumentNullException(nameof(approvalDialog));
        Chat = chat ?? new ChatViewModel(_apiClient);
        Skills = skills ?? new SkillsViewModel(_apiClient);
        Mcp = mcp ?? new McpViewModel(_apiClient);
        GeneratedTools = generatedTools ?? new GeneratedToolsViewModel(_apiClient);
        Memory = memory ?? new MemoryViewModel(_apiClient);
        DesktopVision = desktopVision ?? new DesktopVisionViewModel(_apiClient);
        Scheduler = scheduler ?? new SchedulerViewModel(_apiClient);
        Models = models ?? new ModelsViewModel(_apiClient);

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

    [RelayCommand]
    public void ToggleLightDarkTheme()
    {
        CurrentThemeMode = CurrentThemeMode == AppThemeMode.Dark
            ? AppThemeMode.Light
            : AppThemeMode.Dark;
    }

    private void HideAllViews()
    {
        IsChatViewVisible = false;
        IsTasksViewVisible = false;
        IsTaskHistoryViewVisible = false;
        IsSkillsViewVisible = false;
        IsMcpViewVisible = false;
        IsGeneratedToolsViewVisible = false;
        IsMemoryViewVisible = false;
        IsDesktopVisionViewVisible = false;
        IsSchedulerViewVisible = false;
        IsModelsViewVisible = false;
        IsSettingsViewVisible = false;
    }

    partial void OnIsChatViewVisibleChanged(bool value) => OnPropertyChanged(nameof(CurrentHeaderTitle));
    partial void OnIsTasksViewVisibleChanged(bool value) => OnPropertyChanged(nameof(CurrentHeaderTitle));
    partial void OnIsMcpViewVisibleChanged(bool value) => OnPropertyChanged(nameof(CurrentHeaderTitle));
    partial void OnIsGeneratedToolsViewVisibleChanged(bool value) => OnPropertyChanged(nameof(CurrentHeaderTitle));
    partial void OnIsSkillsViewVisibleChanged(bool value) => OnPropertyChanged(nameof(CurrentHeaderTitle));
    partial void OnIsModelsViewVisibleChanged(bool value) => OnPropertyChanged(nameof(CurrentHeaderTitle));
    partial void OnIsSettingsViewVisibleChanged(bool value) => OnPropertyChanged(nameof(CurrentHeaderTitle));

    [RelayCommand]
    public void ToggleChatHistory()
    {
        IsChatHistoryOpen = !IsChatHistoryOpen;
    }

    [RelayCommand]
    public async Task NewChatAsync()
    {
        ShowChatView();
        await Chat.NewConversationAsync();
    }

    [RelayCommand]
    public void ShowSettingsView()
    {
        HideAllViews();
        IsSettingsViewVisible = true;
        _ = LoadLogsAsync();
        _ = Memory.LoadKnowledgeAndCacheAsync();
    }

    [RelayCommand]
    public async Task LoadLogsAsync()
    {
        IsLoadingLogs = true;
        try
        {
            var resp = await _apiClient.GetLogsAsync(200);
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
    public void ShowMcpServersTab()
    {
        IsMcpServersTab = true;
        IsMcpAddTab = false;
        IsMcpVaultTab = false;
    }

    [RelayCommand]
    public void ShowMcpAddTab()
    {
        IsMcpServersTab = false;
        IsMcpAddTab = true;
        IsMcpVaultTab = false;
    }

    [RelayCommand]
    public void ShowMcpVaultTab()
    {
        IsMcpServersTab = false;
        IsMcpAddTab = false;
        IsMcpVaultTab = true;
    }

    [RelayCommand]
    public void ShowToolsCatalog()
    {
        IsToolsCatalogTab = true;
        IsToolsSynthesisTab = false;
        IsToolsPermissionsTab = false;
        IsToolsHistoryTab = false;
    }

    [RelayCommand]
    public void ShowToolsSynthesis()
    {
        IsToolsCatalogTab = false;
        IsToolsSynthesisTab = true;
        IsToolsPermissionsTab = false;
        IsToolsHistoryTab = false;
    }

    [RelayCommand]
    public void ShowToolsPermissions()
    {
        IsToolsCatalogTab = false;
        IsToolsSynthesisTab = false;
        IsToolsPermissionsTab = true;
        IsToolsHistoryTab = false;
    }

    [RelayCommand]
    public void ShowToolsHistory()
    {
        IsToolsCatalogTab = false;
        IsToolsSynthesisTab = false;
        IsToolsPermissionsTab = false;
        IsToolsHistoryTab = true;
        _ = GeneratedTools.LoadMarketplaceAsync();
    }

    [RelayCommand]
    public void ShowSkillsInstalled()
    {
        IsSkillsInstalledTab = true;
        IsSkillsDiscoveryTab = false;
    }

    [RelayCommand]
    public void ShowSkillsDiscovery()
    {
        IsSkillsInstalledTab = false;
        IsSkillsDiscoveryTab = true;
    }

    [RelayCommand]
    public void ShowChatView()
    {
        HideAllViews();
        IsChatViewVisible = true;
        if (Chat.CurrentConversation != null)
        {
            _ = Chat.SelectConversationAsync(Chat.CurrentConversation);
        }
    }

    [RelayCommand]
    public void ShowModelsView()
    {
        HideAllViews();
        IsModelsViewVisible = true;
        if (IsBackendOnline)
        {
            _ = RefreshStatusAsync();
        }
    }

    [RelayCommand]
    public void ShowModelsInstalledTab()
    {
        IsModelsInstalledTab = true;
        IsModelsDownloadTab = false;
    }

    [RelayCommand]
    public void ShowModelsDownloadTab()
    {
        IsModelsInstalledTab = false;
        IsModelsDownloadTab = true;
    }

    [RelayCommand]
    public void ShowTasksView()
    {
        HideAllViews();
        IsTasksViewVisible = true;
        _ = LoadRecentTasksAsync();
    }

    [RelayCommand]
    public void ShowTaskHistoryView()
    {
        HideAllViews();
        IsTaskHistoryViewVisible = true;
        _ = LoadRecentTasksAsync();
    }

    [RelayCommand]
    public void ShowSkillsView()
    {
        HideAllViews();
        IsSkillsViewVisible = true;
    }

    [RelayCommand]
    public void ShowMcpView()
    {
        HideAllViews();
        IsMcpViewVisible = true;
    }

    [RelayCommand]
    public void ShowGeneratedToolsView()
    {
        HideAllViews();
        IsGeneratedToolsViewVisible = true;
        _ = GeneratedTools.LoadAllAsync();
    }

    [RelayCommand]
    public void ShowMemoryView()
    {
        HideAllViews();
        IsMemoryViewVisible = true;
    }

    [RelayCommand]
    public void ShowDesktopVisionView()
    {
        HideAllViews();
        IsDesktopVisionViewVisible = true;
    }

    [RelayCommand]
    public void ShowSchedulerView()
    {
        HideAllViews();
        IsSchedulerViewVisible = true;
    }

    public async Task InitializeAsync(string repoRoot)
    {
        StatusMessage = "Connecting to NEXORA backend...";
        try
        {
            IsBackendOnline = await _supervisor.EnsureBackendRunningAsync(repoRoot);
            if (IsBackendOnline)
            {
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
                await Memory.LoadAllAsync();
                await Scheduler.LoadSchedulesAsync();
                StatusMessage = IsModelAvailable
                    ? $"Ready · {ActiveModel}"
                    : "No local model installed";
            }
            else
            {
                StatusMessage = "Backend unreachable.";
            }
        }
        catch (Exception ex)
        {
            StatusMessage = $"Initialization error: {ex.Message}";
        }
    }

    [RelayCommand]
    public async Task RefreshStatusAsync()
    {
        try
        {
            var health = await _apiClient.GetHealthAsync();
            IsBackendOnline = health.Status == "ok";

            var modelStatus = await _apiClient.GetModelsStatusAsync();
            IsModelEngineReady = modelStatus.Ready;
            IsModelAvailable = modelStatus.ModelAvailable;
            ActiveModel = (modelStatus.ModelAvailable && !string.IsNullOrWhiteSpace(modelStatus.ActiveModel))
                ? modelStatus.ActiveModel
                : "None";
            Models.ModelsDir = modelStatus.ModelsDir;
            Models.ActiveModel = ActiveModel;
            Models.AccelBackend = modelStatus.AccelBackend;
            StatusMessage = IsModelAvailable
                ? $"Ready · {ActiveModel}"
                : "No local model installed";
            await Models.LoadLocalModelsAsync();
            await Composer.LoadProfilesAsync();

            InstalledModels.Clear();
            if (modelStatus.InstalledModels != null)
            {
                foreach (var model in modelStatus.InstalledModels)
                {
                    InstalledModels.Add(model);
                }
            }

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
        catch
        {
            StatusMessage = "Backend unreachable.";
            IsBackendOnline = false;
            IsModelEngineReady = false;
            IsModelAvailable = false;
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
            var success = await _apiClient.SetActiveModelAsync(value);
            if (success)
            {
                ActiveModel = value;
                Models.ActiveModel = value;
                StatusMessage = $"Ready · {value}";
                await Models.LoadLocalModelsAsync();
                await Composer.LoadProfilesAsync();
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
    public async Task LoadRecentTasksAsync()
    {
        try
        {
            var tasks = await _apiClient.ListTasksAsync();
            RecentTasks.Clear();
            foreach (var t in tasks)
            {
                RecentTasks.Add(t);
            }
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
            var fresh = await _apiClient.GetTaskAsync(task.TaskId);
            TaskDetail.LoadTask(fresh);
            if (fresh.Status == Nexora.Desktop.Models.TaskStatus.WAITING_APPROVAL && fresh.PendingApproval != null)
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
        FilteredRecentTasks.Clear();
        foreach (var t in RecentTasks)
        {
            if (string.IsNullOrEmpty(query)
                || t.TaskId.Contains(query, StringComparison.OrdinalIgnoreCase)
                || t.Prompt.Contains(query, StringComparison.OrdinalIgnoreCase)
                || t.Status.ToString().Contains(query, StringComparison.OrdinalIgnoreCase)
                || (t.Routing?.ProfileId?.Contains(query, StringComparison.OrdinalIgnoreCase) ?? false))
            {
                FilteredRecentTasks.Add(t);
            }
        }
        OnPropertyChanged(nameof(TotalTasksCount));
        OnPropertyChanged(nameof(HasNoFilteredTasks));
    }

    private void OnTaskCreated(AgentTask task)
    {
        RecentTasks.Insert(0, task);
        ApplyTaskHistoryFilter();
        TaskDetail.LoadTask(task);
    }

    private void OnApprovalDecided(AgentTask task)
    {
        TaskDetail.LoadTask(task);
    }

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
        }

        if (string.IsNullOrEmpty(item.TargetId))
        {
            ShowMcpView();
            ShowMcpAddTab();
        }
        else
        {
            var match = System.Linq.Enumerable.FirstOrDefault(
                Mcp.Servers,
                s => string.Equals(s.Config.Id, item.TargetId, StringComparison.OrdinalIgnoreCase));
            if (match != null)
            {
                Mcp.SelectServer(match);
            }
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
                    try
                    {
                        var task = await _apiClient.GetTaskAsync(item.TargetId);
                        if (task != null)
                        {
                            TaskDetail.LoadTask(task);
                            if (task.Status == Nexora.Desktop.Models.TaskStatus.WAITING_APPROVAL && task.PendingApproval != null)
                            {
                                ApprovalDialog.SetApproval(task.PendingApproval);
                            }
                        }
                        await LoadRecentTasksAsync();
                    }
                    catch
                    {
                        // Ignore lookup error if task is pending or not created yet
                    }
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
                    var match = System.Linq.Enumerable.FirstOrDefault(
                        Mcp.Servers,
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
                ShowDesktopVisionView();
                if (string.IsNullOrWhiteSpace(DesktopVision.AutonomyGoal) && !string.IsNullOrWhiteSpace(item.Summary))
                {
                    DesktopVision.AutonomyGoal = item.Summary;
                }
                break;
            case WorkItemIntent.Schedule:
                ShowSchedulerView();
                if (string.IsNullOrWhiteSpace(Scheduler.FormName) && !string.IsNullOrWhiteSpace(item.Summary))
                {
                    Scheduler.FormName = item.Summary;
                }
                if (string.IsNullOrWhiteSpace(Scheduler.FormPromptTemplate) && !string.IsNullOrWhiteSpace(item.Summary))
                {
                    Scheduler.FormPromptTemplate = item.Summary;
                }
                break;
            default:
                ShowTasksView();
                break;
        }
    }
}
