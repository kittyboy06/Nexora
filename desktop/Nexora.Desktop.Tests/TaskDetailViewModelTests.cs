using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;
using Moq;
using Nexora.Desktop.Models;
using Nexora.Desktop.Services;
using Nexora.Desktop.ViewModels;
using Xunit;
using TaskStatus = Nexora.Desktop.Models.TaskStatus;

namespace Nexora.Desktop.Tests;

public class TaskDetailViewModelTests
{
    [Fact]
    public void LoadTask_PopulatesExecutionTraceEntries()
    {
        var mockApi = new Mock<INexoraApiClient>();
        var mockPoller = new Mock<ITaskPoller>();
        var vm = new TaskDetailViewModel(mockApi.Object, mockPoller.Object);

        var task = new AgentTask(
            TaskId: "t1",
            Prompt: "Summarize README",
            Status: TaskStatus.COMPLETED,
            ExecutionTrace: new List<StepResult>
            {
                new(StepId: 1, ToolName: "read_file", Status: StepStatus.SUCCEEDED, Output: "Done", DurationMs: 42.0),
                new(StepId: 2, ToolName: "write_file", Status: StepStatus.FAILED, Error: "Permission denied", DurationMs: 5.0),
            });

        vm.LoadTask(task);

        Assert.True(vm.HasCurrentTask);
        Assert.True(vm.HasExecutionTrace);
        Assert.Equal(2, vm.ExecutionTraceItems.Count);
        Assert.Equal("read_file", vm.ExecutionTraceItems[0].ToolName);
        Assert.Equal("Done", vm.ExecutionTraceItems[0].OutputSummary);
        Assert.Equal("42 ms", vm.ExecutionTraceItems[0].DurationLabel);
        Assert.Equal("Permission denied", vm.ExecutionTraceItems[1].ErrorText);
        Assert.False(vm.CanCancel);
    }

    [Fact]
    public async Task ApproveAndCancel_InvokeTaskApiAndUpdateTask()
    {
        var mockApi = new Mock<INexoraApiClient>();
        var mockPoller = new Mock<ITaskPoller>();
        var vm = new TaskDetailViewModel(mockApi.Object, mockPoller.Object);

        var waitingTask = new AgentTask(
            TaskId: "t2",
            Prompt: "Delete temp",
            Status: TaskStatus.WAITING_APPROVAL,
            PendingApproval: new ActionApproval(
                ApprovalId: "app_1",
                TaskId: "t2",
                StepId: 1,
                ToolName: "delete_file",
                ArgumentHash: "sha256:abc123",
                ExpiresAt: DateTimeOffset.UtcNow.AddMinutes(5)));

        mockApi.Setup(c => c.DecideApprovalAsync("t2", "app_1", true, It.IsAny<CancellationToken>()))
            .ReturnsAsync(waitingTask with { Status = TaskStatus.EXECUTING, PendingApproval = null });
        mockApi.Setup(c => c.CancelTaskAsync("t2", It.IsAny<CancellationToken>()))
            .ReturnsAsync(waitingTask with { Status = TaskStatus.CANCELLED, PendingApproval = null });

        vm.LoadTask(waitingTask);
        Assert.True(vm.HasPendingApproval);
        Assert.True(vm.CanCancel);

        await vm.ApprovePendingCommand.ExecuteAsync(null);
        Assert.Equal(TaskStatus.EXECUTING, vm.CurrentTaskStatus);
        mockPoller.Verify(p => p.StartPolling("t2", null), Times.Once);

        await vm.CancelTaskCommand.ExecuteAsync(null);
        Assert.Equal(TaskStatus.CANCELLED, vm.CurrentTaskStatus);
        mockPoller.Verify(p => p.StopPolling(), Times.Once);
    }
}
