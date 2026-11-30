using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;
using Moq;
using Nexora.Desktop.Models;
using Nexora.Desktop.Services;
using Nexora.Desktop.ViewModels;
using Xunit;

namespace Nexora.Desktop.Tests;

public class ModelsViewModelTests
{
    [Fact]
    public async Task LoadLocalModelsAsync_PopulatesInventoryAndDir()
    {
        var mockClient = new Mock<INexoraApiClient>();
        mockClient.Setup(c => c.ListLocalModelsAsync(It.IsAny<CancellationToken>()))
            .ReturnsAsync(new ModelListResponseDto(
                Models: new List<LocalModelItemDto>
                {
                    new("qwen/qwen2.5-3b-q4_k_m.gguf", "qwen2.5-3b-q4_k_m.gguf", "C:\\models\\qwen2.5-3b-q4_k_m.gguf", 2000000000, Quantization: "Q4_K_M")
                },
                Count: 1,
                ModelsDir: "C:\\models"
            ));

        var vm = new ModelsViewModel(mockClient.Object);
        await vm.LoadLocalModelsAsync();

        Assert.Equal("C:\\models", vm.ModelsDir);
        var model = Assert.Single(vm.LocalModels);
        Assert.Equal("Q4_K_M", model.Quantization);
    }

    [Fact]
    public async Task BrowseAndDownloadHfRepo_StartsJobAndTracksQueue()
    {
        var mockClient = new Mock<INexoraApiClient>();
        var fileEntry = new HuggingFaceFileEntryDto("model-Q4_K_M.gguf", 123456, "abc", "Q4_K_M", new List<string> { "model-Q4_K_M.gguf" });
        mockClient.Setup(c => c.ListHuggingFaceFilesAsync("Qwen/Test-GGUF", "main", It.IsAny<CancellationToken>()))
            .ReturnsAsync(new HuggingFaceRepoFilesResponseDto("Qwen/Test-GGUF", "main", new List<HuggingFaceFileEntryDto> { fileEntry }));
        mockClient.Setup(c => c.StartModelDownloadAsync("Qwen/Test-GGUF", "model-Q4_K_M.gguf", "main", It.IsAny<CancellationToken>()))
            .ReturnsAsync(new ModelDownloadJobDto("dl_1", "Qwen/Test-GGUF", "model-Q4_K_M.gguf", "main", "queued", 0, 123456, 0.0));

        var vm = new ModelsViewModel(mockClient.Object)
        {
            HfRepoId = "Qwen/Test-GGUF"
        };

        await vm.BrowseHuggingFaceRepoAsync();
        Assert.Single(vm.HfFiles);

        await vm.DownloadHfFileAsync(fileEntry);
        var job = Assert.Single(vm.DownloadJobs);
        Assert.Equal("dl_1", job.JobId);
        Assert.Equal("queued", job.Status);
    }

    [Fact]
    public async Task ActivateAndDeleteModel_UpdatesState()
    {
        var mockClient = new Mock<INexoraApiClient>();
        var item = new LocalModelItemDto("m.gguf", "m.gguf", "C:\\models\\m.gguf");
        mockClient.Setup(c => c.SetActiveModelAsync("m.gguf", It.IsAny<CancellationToken>())).ReturnsAsync(true);
        mockClient.Setup(c => c.ListLocalModelsAsync(It.IsAny<CancellationToken>()))
            .ReturnsAsync(new ModelListResponseDto(new List<LocalModelItemDto> { item with { IsActive = true, IsLoaded = true } }, 1, "C:\\models"));
        mockClient.Setup(c => c.DeleteLocalModelAsync("m.gguf", It.IsAny<CancellationToken>())).ReturnsAsync(true);

        var vm = new ModelsViewModel(mockClient.Object);
        vm.LocalModels.Add(item);

        await vm.ActivateModelAsync(item);
        Assert.Equal("m.gguf", vm.ActiveModel);

        await vm.DeleteModelAsync(item);
        Assert.Empty(vm.LocalModels);
    }

    [Fact]
    public async Task RegisterAirLlmModel_AddsToInventoryAndClearsInput()
    {
        var mockClient = new Mock<INexoraApiClient>();
        var registered = new LocalModelItemDto(
            "Qwen/Qwen2.5-72B-Instruct",
            "Qwen2.5-72B-Instruct",
            "Qwen/Qwen2.5-72B-Instruct",
            RepoId: "Qwen/Qwen2.5-72B-Instruct",
            Quantization: "AirLLM (4bit)",
            Runtime: "airllm",
            Compression: "4bit");

        mockClient.Setup(c => c.RegisterAirLlmModelAsync("Qwen/Qwen2.5-72B-Instruct", "4bit", 2048, It.IsAny<CancellationToken>()))
            .ReturnsAsync(new AirLLMRegisterResponseDto("ok", registered, null));
        mockClient.Setup(c => c.ListLocalModelsAsync(It.IsAny<CancellationToken>()))
            .ReturnsAsync(new ModelListResponseDto(new List<LocalModelItemDto> { registered }, 1, "C:\\models"));

        var vm = new ModelsViewModel(mockClient.Object)
        {
            AirLlmRepoId = "Qwen/Qwen2.5-72B-Instruct",
            AirLlmCompression = "4bit"
        };

        await vm.RegisterAirLlmModelCommand.ExecuteAsync(null);

        Assert.Equal(string.Empty, vm.AirLlmRepoId);
        Assert.Single(vm.LocalModels);
        Assert.Equal("AIRLLM", vm.LocalModels[0].RuntimeBadge);
    }

    [Fact]
    public async Task RefreshDownloadsAsync_UpdatesProgressSpeedAndActiveIndicators()
    {
        var mockClient = new Mock<INexoraApiClient>();
        var downloadingJob = new ModelDownloadJobDto(
            JobId: "dl_fast",
            RepoId: "unsloth/Qwen3.5-4B-GGUF",
            Filename: "Qwen3.5-4B-Q4_K_M.gguf",
            Revision: "main",
            Status: "downloading",
            BytesDownloaded: 1024L * 1024L * 512L,
            TotalBytes: 1024L * 1024L * 1024L,
            ProgressPercent: 46.0,
            SpeedBps: 1024.0 * 1024.0 * 50.0);

        mockClient.Setup(c => c.ListModelDownloadsAsync(It.IsAny<CancellationToken>()))
            .ReturnsAsync(new List<ModelDownloadJobDto> { downloadingJob });

        var vm = new ModelsViewModel(mockClient.Object);
        await vm.RefreshDownloadsAsync();

        Assert.True(vm.HasActiveDownloads);
        Assert.Equal(1, vm.ActiveDownloadsCount);
        Assert.Equal("46%", vm.ActiveDownloadBadgeText);
        Assert.Contains("50 MB/s", vm.DownloadStatusSummary);
        Assert.Equal("50 MB/s", downloadingJob.SpeedDisplay);
        Assert.Equal("46%", downloadingJob.ProgressDisplay);
        Assert.True(downloadingJob.CanCancel);
    }

    [Fact]
    public void LocalModelItemDto_ActiveUnloadedModel_OffersLoadAction()
    {
        var activeUnloaded = new LocalModelItemDto("qwen.gguf", "qwen.gguf", "D:\\models\\qwen.gguf", IsActive: true, IsLoaded: false);
        Assert.True(activeUnloaded.CanActivateOrLoad);
        Assert.Equal("Load", activeUnloaded.ActionButtonLabel);

        var activeLoaded = activeUnloaded with { IsLoaded = true };
        Assert.False(activeLoaded.CanActivateOrLoad);

        var inactive = new LocalModelItemDto("other.gguf", "other.gguf", "D:\\models\\other.gguf", IsActive: false, IsLoaded: false);
        Assert.True(inactive.CanActivateOrLoad);
        Assert.Equal("Activate", inactive.ActionButtonLabel);
    }

    [Fact]
    public async Task LoadLocalModelsAsync_UpdatesActiveModelItemLoadedStateDynamically()
    {
        var mockClient = new Mock<INexoraApiClient>();
        var unloaded = new LocalModelItemDto("qwen.gguf", "qwen.gguf", "D:\\models\\qwen.gguf", SizeBytes: 4_000_000_000, IsActive: true, IsLoaded: false);
        var loaded = unloaded with { IsLoaded = true };

        mockClient.SetupSequence(c => c.ListLocalModelsAsync(It.IsAny<CancellationToken>()))
            .ReturnsAsync(new ModelListResponseDto(new List<LocalModelItemDto> { unloaded }, 1, "D:\\models"))
            .ReturnsAsync(new ModelListResponseDto(new List<LocalModelItemDto> { loaded }, 1, "D:\\models"));

        var vm = new ModelsViewModel(mockClient.Object);
        await vm.LoadLocalModelsAsync();

        Assert.NotNull(vm.ActiveModelItem);
        Assert.False(vm.ActiveModelItem!.IsLoaded);
        Assert.Equal("Active · Not loaded yet", vm.ActiveModelItem.HeroStatusLabel);

        await vm.LoadLocalModelsAsync();

        Assert.NotNull(vm.ActiveModelItem);
        Assert.True(vm.ActiveModelItem!.IsLoaded);
        Assert.Equal("Loaded in runtime", vm.ActiveModelItem.HeroStatusLabel);
        Assert.Equal("Reload", vm.ActiveModelItem.HeroActionLabel);
    }
}
