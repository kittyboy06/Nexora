using System;
using Moq;
using Nexora.Desktop.Models;
using Nexora.Desktop.Services;
using Nexora.Desktop.ViewModels;
using Xunit;

namespace Nexora.Desktop.Tests;

public class ThemeAndConverterTests
{
    private readonly MainViewModel _mainVm;

    public ThemeAndConverterTests()
    {
        var mockApiClient = new Mock<INexoraApiClient>();
        var mockSupervisor = new Mock<IBackendSupervisor>();
        var mockPoller = new Mock<ITaskPoller>();

        var composer = new TaskComposerViewModel(mockApiClient.Object);
        var taskDetail = new TaskDetailViewModel(mockApiClient.Object, mockPoller.Object);
        var approvalDialog = new ApprovalDialogViewModel(mockApiClient.Object);

        _mainVm = new MainViewModel(
            mockApiClient.Object,
            mockSupervisor.Object,
            composer,
            taskDetail,
            approvalDialog
        );
    }

    [Fact]
    public void SetTheme_Light_UpdatesPropertyAndFiresEvent()
    {
        AppThemeMode? receivedMode = null;
        _mainVm.ThemeChanged += mode => receivedMode = mode;

        _mainVm.SetTheme("light");

        Assert.Equal(AppThemeMode.Light, _mainVm.CurrentThemeMode);
        Assert.Equal(AppThemeMode.Light, receivedMode);
    }

    [Fact]
    public void SetTheme_Dark_UpdatesPropertyAndFiresEvent()
    {
        AppThemeMode? receivedMode = null;
        _mainVm.ThemeChanged += mode => receivedMode = mode;

        _mainVm.SetTheme("dark");

        Assert.Equal(AppThemeMode.Dark, _mainVm.CurrentThemeMode);
        Assert.Equal(AppThemeMode.Dark, receivedMode);
    }

    [Fact]
    public void SetTheme_System_UpdatesPropertyAndFiresEvent()
    {
        _mainVm.SetTheme("dark");

        AppThemeMode? receivedMode = null;
        _mainVm.ThemeChanged += mode => receivedMode = mode;

        _mainVm.SetTheme("system");

        Assert.Equal(AppThemeMode.SystemDefault, _mainVm.CurrentThemeMode);
        Assert.Equal(AppThemeMode.SystemDefault, receivedMode);
    }

    [Theory]
    [InlineData(AppThemeMode.SystemDefault, 0)]
    [InlineData(AppThemeMode.Light, 1)]
    [InlineData(AppThemeMode.Dark, 2)]
    public void AppThemeMode_EnumValues_MatchExpected(AppThemeMode mode, int expectedValue)
    {
        Assert.Equal(expectedValue, (int)mode);
    }

    [Fact]
    public void ShowSettingsView_SwitchesVisibilityFlagsExclusively()
    {
        _mainVm.ShowSettingsView();

        Assert.True(_mainVm.IsSettingsViewVisible);
        Assert.False(_mainVm.IsChatViewVisible);
        Assert.False(_mainVm.IsTasksViewVisible);
        Assert.False(_mainVm.IsGeneratedToolsViewVisible);
        Assert.False(_mainVm.IsSkillsViewVisible);
        Assert.False(_mainVm.IsModelsViewVisible);
    }

    [Fact]
    public void ToggleChatHistory_TogglesStateWithoutChangingActiveView()
    {
        _mainVm.ShowTasksView();
        _mainVm.IsChatHistoryOpen = false;

        _mainVm.ToggleChatHistory();

        Assert.True(_mainVm.IsTasksViewVisible);
        Assert.False(_mainVm.IsChatViewVisible);
        Assert.True(_mainVm.IsChatHistoryOpen);

        _mainVm.ToggleChatHistory();
        Assert.True(_mainVm.IsTasksViewVisible);
        Assert.False(_mainVm.IsChatHistoryOpen);
    }

    [Fact]
    public void FileUiPreferencesService_PersistsAndRestoresThemeMode()
    {
        var tempPath = System.IO.Path.Combine(System.IO.Path.GetTempPath(), $"nexora_ui_test_{Guid.NewGuid():N}.json");
        try
        {
            var prefs = new FileUiPreferencesService(tempPath);
            Assert.Equal(AppThemeMode.SystemDefault, prefs.LoadThemeMode());

            var vm = new MainViewModel(
                new Mock<INexoraApiClient>().Object,
                new Mock<IBackendSupervisor>().Object,
                new TaskComposerViewModel(new Mock<INexoraApiClient>().Object),
                new TaskDetailViewModel(new Mock<INexoraApiClient>().Object, new Mock<ITaskPoller>().Object),
                new ApprovalDialogViewModel(new Mock<INexoraApiClient>().Object),
                preferences: prefs
            );
            vm.SetTheme("light");

            Assert.Equal(AppThemeMode.Light, prefs.LoadThemeMode());

            var reloadedVm = new MainViewModel(
                new Mock<INexoraApiClient>().Object,
                new Mock<IBackendSupervisor>().Object,
                new TaskComposerViewModel(new Mock<INexoraApiClient>().Object),
                new TaskDetailViewModel(new Mock<INexoraApiClient>().Object, new Mock<ITaskPoller>().Object),
                new ApprovalDialogViewModel(new Mock<INexoraApiClient>().Object),
                preferences: prefs
            );
            Assert.Equal(AppThemeMode.Light, reloadedVm.CurrentThemeMode);
        }
        finally
        {
            if (System.IO.File.Exists(tempPath)) System.IO.File.Delete(tempPath);
        }
    }

    [Fact]
    public async System.Threading.Tasks.Task RefreshStatusAsync_HidesStaleModelNameWhenNoModelAvailable()
    {
        var mockApi = new Mock<INexoraApiClient>();
        mockApi.Setup(c => c.GetHealthAsync(It.IsAny<System.Threading.CancellationToken>()))
            .ReturnsAsync(new HealthResponse("ok"));
        mockApi.Setup(c => c.GetModelsStatusAsync(It.IsAny<System.Threading.CancellationToken>()))
            .ReturnsAsync(new LocalModelStatusResponse(
                Ready: true,
                ModelAvailable: false,
                ActiveModel: "Qwen3.5-2B-Q4_K_M.gguf",
                ModelsDir: "E:\\Models",
                InstalledModels: new System.Collections.Generic.List<string>()));
        mockApi.Setup(c => c.ListLocalModelsAsync(It.IsAny<System.Threading.CancellationToken>()))
            .ReturnsAsync(new ModelListResponseDto(new System.Collections.Generic.List<LocalModelItemDto>(), 0, "E:\\Models"));
        mockApi.Setup(c => c.GetModelProfilesAsync(It.IsAny<bool>(), It.IsAny<System.Threading.CancellationToken>()))
            .ReturnsAsync(new ModelProfileListResponse(new System.Collections.Generic.List<ModelProfileStatus>(), 0));

        var vm = new MainViewModel(
            mockApi.Object,
            new Mock<IBackendSupervisor>().Object,
            new TaskComposerViewModel(mockApi.Object),
            new TaskDetailViewModel(mockApi.Object, new Mock<ITaskPoller>().Object),
            new ApprovalDialogViewModel(mockApi.Object));

        await vm.RefreshStatusAsync();

        Assert.False(vm.IsModelAvailable);
        Assert.Equal("None", vm.ActiveModel);
        Assert.Equal("No local model", vm.HeaderModelStatus);
    }

    [Fact]
    public void CurrentHeaderTitle_TracksActiveViewAndToggleLightDarkSwitchesTheme()
    {
        Assert.Equal("New conversation", _mainVm.CurrentHeaderTitle);

        _mainVm.ShowTasksView();
        Assert.Equal("Tasks", _mainVm.CurrentHeaderTitle);

        _mainVm.ShowGeneratedToolsView();
        Assert.Equal("Tools", _mainVm.CurrentHeaderTitle);

        _mainVm.ShowSkillsView();
        Assert.Equal("Skills", _mainVm.CurrentHeaderTitle);

        _mainVm.ShowModelsView();
        Assert.Equal("Models", _mainVm.CurrentHeaderTitle);

        _mainVm.ShowSettingsView();
        Assert.Equal("Settings", _mainVm.CurrentHeaderTitle);

        _mainVm.SetTheme("light");
        _mainVm.ToggleLightDarkTheme();
        Assert.Equal(AppThemeMode.Dark, _mainVm.CurrentThemeMode);

        _mainVm.ToggleLightDarkTheme();
        Assert.Equal(AppThemeMode.Light, _mainVm.CurrentThemeMode);
    }

    [Fact]
    public async System.Threading.Tasks.Task TriggerEmergencyStopCommand_CallsDesktopEmergencyApi()
    {
        var mockApi = new Mock<INexoraApiClient>();
        mockApi.Setup(c => c.TriggerEmergencyStopAsync("Stop now", It.IsAny<System.Threading.CancellationToken>()))
            .ReturnsAsync(true);

        var vm = new MainViewModel(
            mockApi.Object,
            new Mock<IBackendSupervisor>().Object,
            new TaskComposerViewModel(mockApi.Object),
            new TaskDetailViewModel(mockApi.Object, new Mock<ITaskPoller>().Object),
            new ApprovalDialogViewModel(mockApi.Object));

        await vm.TriggerEmergencyStopCommand.ExecuteAsync("Stop now");

        Assert.True(vm.BackendStatus.IsEmergencyStopActive);
        mockApi.Verify(c => c.TriggerEmergencyStopAsync("Stop now", It.IsAny<System.Threading.CancellationToken>()), Times.Once);
    }
}
