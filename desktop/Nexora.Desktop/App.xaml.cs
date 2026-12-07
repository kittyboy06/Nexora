using System;
using System.IO;
using System.Net.Http;
using Microsoft.UI.Xaml;
using Nexora.Desktop.Services;
using Nexora.Desktop.ViewModels;
using Nexora.Desktop.Views;

namespace Nexora.Desktop;

public partial class App : Application
{
    public static MainWindow? MainWindowInstance { get; private set; }
    public static CompanionWindow? CompanionWindowInstance { get; private set; }
    public static MainViewModel? MainViewModelInstance { get; private set; }

    private TrayIconService? _trayIconService;
    private BackendSupervisor? _supervisor;
    private HttpClient? _httpClient;

    public App()
    {
        InitializeComponent();
        UnhandledException += (_, args) =>
        {
            var msg = $"[{DateTimeOffset.Now:O}] UnhandledException: {args.Message}\n{args.Exception}\n";
            try
            {
                File.WriteAllText(Path.Combine(Path.GetTempPath(), "nexora_unhandled.log"), msg);
            }
            catch
            {
                // Ignore log write failures
            }
        };
    }

    protected override void OnLaunched(LaunchActivatedEventArgs args)
    {
        _httpClient = new HttpClient { BaseAddress = new Uri("http://127.0.0.1:8000") };
        var apiClient = new NexoraApiClient(_httpClient);
        _supervisor = new BackendSupervisor(_httpClient);
        var poller = new TaskPoller(apiClient);

        var composer = new TaskComposerViewModel(apiClient);
        var taskDetail = new TaskDetailViewModel(apiClient, poller);
        var approvalDialog = new ApprovalDialogViewModel(apiClient);
        var chat = new ChatViewModel(apiClient);
        var skills = new SkillsViewModel(apiClient);
        var mcp = new McpViewModel(apiClient);

        var mainViewModel = new MainViewModel(
            apiClient,
            _supervisor,
            composer,
            taskDetail,
            approvalDialog,
            chat,
            skills,
            mcp,
            preferences: new FileUiPreferencesService());
        MainViewModelInstance = mainViewModel;

        var window = new MainWindow(mainViewModel);
        MainWindowInstance = window;
        window.Activate();

        _trayIconService = new TrayIconService(
            window,
            onShowCompanion: ShowCompanionWindow,
            onExit: ExitApplication);
        _trayIconService.Initialize();

        var repoRoot = Directory.GetCurrentDirectory();
        _ = mainViewModel.InitializeAsync(repoRoot);
    }

    public static void ShowCompanionWindow()
    {
        if (MainViewModelInstance == null)
        {
            return;
        }

        if (CompanionWindowInstance == null)
        {
            var companion = new CompanionWindow(MainViewModelInstance);
            void OnClosed(object sender, WindowEventArgs args)
            {
                companion.Closed -= OnClosed;
                if (ReferenceEquals(CompanionWindowInstance, companion))
                {
                    CompanionWindowInstance = null;
                }
            }
            companion.Closed += OnClosed;
            CompanionWindowInstance = companion;
        }
        CompanionWindowInstance.Activate();
    }

    public void ExitApplication()
    {
        _trayIconService?.Dispose();
        _supervisor?.Dispose();
        MainViewModelInstance?.Dispose();
        _httpClient?.Dispose();
        CompanionWindowInstance?.Close();
        MainWindowInstance?.Close();
        Exit();
    }
}
