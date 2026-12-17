using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;
using Moq;
using Nexora.Desktop.Models;
using Nexora.Desktop.Services;
using Nexora.Desktop.ViewModels;
using Xunit;

namespace Nexora.Desktop.Tests;

public class ToolsMarketplaceTests
{
    private static List<CentralToolItemDto> SampleCatalog() => new()
    {
        new CentralToolItemDto
        {
            Name = "code_search",
            Description = "Search source files",
            Source = "native",
            Category = "05 Software Engineering",
            RiskLevel = "SAFE",
            DefaultRiskLevel = "SAFE",
            Enabled = true,
        },
        new CentralToolItemDto
        {
            Name = "mcp__github__list_issues",
            Description = "List GitHub issues",
            Source = "mcp",
            SourceId = "github",
            Category = "07 Git & Repo",
            RiskLevel = "CONTROLLED",
            DefaultRiskLevel = "CONTROLLED",
            Enabled = true,
        },
        new CentralToolItemDto
        {
            Name = "gen__slugify",
            Description = "Generated slug helper",
            Source = "generated",
            Category = "15 Workflow & Skills",
            RiskLevel = "SENSITIVE",
            DefaultRiskLevel = "SENSITIVE",
            Enabled = false,
        },
    };

    [Fact]
    public async Task LoadMarketplaceAsync_PopulatesCatalogFilterAndHistory()
    {
        var mockClient = new Mock<INexoraApiClient>();
        mockClient
            .Setup(c => c.GetRegisteredToolsAsync(null, null, It.IsAny<CancellationToken>()))
            .ReturnsAsync(SampleCatalog());
        mockClient
            .Setup(c => c.GetToolExecutionHistoryAsync(null, null, 100, It.IsAny<CancellationToken>()))
            .ReturnsAsync(new List<ToolExecutionEntryDto>
            {
                new()
                {
                    ExecutionId = "tex_1",
                    TaskId = "task_1",
                    ToolName = "code_search",
                    Source = "native",
                    Status = "SUCCEEDED",
                    RiskLevel = "SAFE",
                    DurationMs = 4.2,
                    Summary = "1 match",
                    CreatedAt = "2026-01-01T00:00:00Z",
                },
            });

        var vm = new GeneratedToolsViewModel(mockClient.Object);
        await vm.LoadMarketplaceCommand.ExecuteAsync(null);

        Assert.Equal(3, vm.RegisteredTools.Count);
        Assert.Equal(3, vm.FilteredRegisteredTools.Count);
        Assert.Single(vm.ExecutionHistory);
        Assert.Equal("3 tools · 2 enabled", vm.MarketplaceSummaryLabel);

        vm.SelectedSourceFilter = "mcp";
        Assert.Single(vm.FilteredRegisteredTools);
        Assert.Equal("mcp__github__list_issues", vm.FilteredRegisteredTools[0].Name);

        vm.SelectedSourceFilter = "All";
        vm.ToolSearchQuery = "slug";
        Assert.Single(vm.FilteredRegisteredTools);
        Assert.Equal("gen__slugify", vm.FilteredRegisteredTools[0].Name);
    }

    [Fact]
    public async Task ToggleAndCycleRisk_PatchBackendAndUpdateCatalog()
    {
        var mockClient = new Mock<INexoraApiClient>();
        var items = SampleCatalog();
        mockClient
            .Setup(c => c.GetRegisteredToolsAsync(null, null, It.IsAny<CancellationToken>()))
            .ReturnsAsync(items);
        mockClient
            .Setup(c => c.GetToolExecutionHistoryAsync(null, null, 100, It.IsAny<CancellationToken>()))
            .ReturnsAsync(new List<ToolExecutionEntryDto>());
        mockClient
            .Setup(c => c.PatchRegisteredToolAsync(
                "code_search",
                It.Is<CentralToolPatchRequestDto>(r => r.Enabled == false),
                It.IsAny<CancellationToken>()))
            .ReturnsAsync(new CentralToolItemDto
            {
                Name = "code_search",
                Description = "Search source files",
                Source = "native",
                Category = "05 Software Engineering",
                RiskLevel = "SAFE",
                Enabled = false,
            });
        mockClient
            .Setup(c => c.PatchRegisteredToolAsync(
                "code_search",
                It.Is<CentralToolPatchRequestDto>(r => r.RiskLevel == "CONTROLLED"),
                It.IsAny<CancellationToken>()))
            .ReturnsAsync(new CentralToolItemDto
            {
                Name = "code_search",
                Description = "Search source files",
                Source = "native",
                Category = "05 Software Engineering",
                RiskLevel = "CONTROLLED",
                Enabled = false,
            });

        var vm = new GeneratedToolsViewModel(mockClient.Object);
        await vm.LoadMarketplaceCommand.ExecuteAsync(null);

        await vm.ToggleRegisteredToolCommand.ExecuteAsync(vm.FilteredRegisteredTools[0]);
        Assert.False(vm.RegisteredTools[0].Enabled);

        await vm.CycleRegisteredToolRiskCommand.ExecuteAsync(vm.FilteredRegisteredTools[0]);
        Assert.Equal("CONTROLLED", vm.RegisteredTools[0].RiskLevel);
    }

    [Fact]
    public void MainViewModel_ToolsTabSwitching_UpdatesActiveSubTabFlags()
    {
        var mockClient = new Mock<INexoraApiClient>();
        mockClient
            .Setup(c => c.GetRegisteredToolsAsync(null, null, It.IsAny<CancellationToken>()))
            .ReturnsAsync(new List<CentralToolItemDto>());
        mockClient
            .Setup(c => c.GetToolExecutionHistoryAsync(null, null, 100, It.IsAny<CancellationToken>()))
            .ReturnsAsync(new List<ToolExecutionEntryDto>());

        var supervisor = new Mock<IBackendSupervisor>().Object;
        var composer = new TaskComposerViewModel(mockClient.Object);
        var detail = new TaskDetailViewModel(mockClient.Object, new Mock<ITaskPoller>().Object);
        var approval = new ApprovalDialogViewModel(mockClient.Object);

        var main = new MainViewModel(mockClient.Object, supervisor, composer, detail, approval);
        main.ShowToolsSynthesisCommand.Execute(null);
        Assert.False(main.IsToolsCatalogTab);
        Assert.True(main.IsToolsSynthesisTab);
        Assert.False(main.IsToolsPermissionsTab);
        Assert.False(main.IsToolsHistoryTab);

        main.ShowToolsPermissionsCommand.Execute(null);
        Assert.True(main.IsToolsPermissionsTab);
        Assert.False(main.IsToolsSynthesisTab);

        main.ShowToolsHistoryCommand.Execute(null);
        Assert.True(main.IsToolsHistoryTab);
        Assert.False(main.IsToolsPermissionsTab);

        main.ShowToolsCatalogCommand.Execute(null);
        Assert.True(main.IsToolsCatalogTab);
        Assert.False(main.IsToolsHistoryTab);
    }
}
