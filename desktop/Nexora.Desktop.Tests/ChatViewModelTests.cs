using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;
using Moq;
using Nexora.Desktop.Models;
using Nexora.Desktop.Services;
using Nexora.Desktop.ViewModels;
using Xunit;

namespace Nexora.Desktop.Tests;

public class ChatViewModelTests
{
    private static Mock<IConversationApi> CreateDefaultConversationMock()
    {
        var mock = new Mock<IConversationApi>();
        mock.Setup(c => c.ListConversationsAsync(It.IsAny<CancellationToken>()))
            .ReturnsAsync(new List<Conversation>());
        mock.Setup(c => c.CreateConversationAsync(It.IsAny<string?>(), It.IsAny<CancellationToken>()))
            .ReturnsAsync((string? title, CancellationToken _) => new Conversation(
                "conv_1",
                title ?? "New Conversation",
                DateTimeOffset.UtcNow,
                DateTimeOffset.UtcNow,
                false,
                new(),
                new()));
        mock.Setup(c => c.StreamChatMessageAsync(
                It.IsAny<string>(),
                It.IsAny<string>(),
                It.IsAny<Action<string>>(),
                It.IsAny<ChatMode>(),
                It.IsAny<string?>(),
                It.IsAny<CancellationToken>()))
            .ReturnsAsync((string convId, string content, Action<string> onToken, ChatMode mode, string? _, CancellationToken _) =>
            {
                var reply = $"Echo response to: {content}";
                onToken(reply);
                return new ConversationMessageResponse(
                    new ConversationMessage("msg_2", convId, "assistant", reply, mode, "qwen2.5-3b", null, new(), DateTimeOffset.UtcNow),
                    null);
            });
        return mock;
    }

    [Fact]
    public async Task LoadConversationsAsync_WhenEmpty_CreatesNewConversation()
    {
        var mock = CreateDefaultConversationMock();
        using var vm = new ChatViewModel(mock.Object);

        await vm.LoadConversationsAsync();

        mock.Verify(c => c.CreateConversationAsync(It.IsAny<string?>(), It.IsAny<CancellationToken>()), Times.Once);
        Assert.Single(vm.Conversations);
        Assert.NotNull(vm.CurrentConversation);
    }

    [Fact]
    public async Task SendMessageAsync_AddsUserAndAssistantMessages()
    {
        var mock = CreateDefaultConversationMock();
        using var vm = new ChatViewModel(mock.Object);
        await vm.LoadConversationsAsync();

        vm.ComposerText = "Hello Nexora";
        await vm.SendMessageAsync();

        Assert.Equal(2, vm.Messages.Count);
        Assert.Equal("user", vm.Messages[0].Role);
        Assert.Equal("Hello Nexora", vm.Messages[0].Content);
        Assert.Equal("assistant", vm.Messages[1].Role);
        Assert.Contains("Echo response to: Hello Nexora", vm.Messages[1].Content);
    }

    [Fact]
    public async Task SendMessageAsync_WhenWorkItemReturned_PopulatesWorkItems()
    {
        var mock = CreateDefaultConversationMock();
        var workItem = new ConversationWorkItem(
            WorkItemId: "wi_123",
            ConversationId: "conv_1",
            SourceMessageId: "msg_user",
            Intent: WorkItemIntent.Task,
            TargetModule: "agent.task",
            TargetId: "task_456",
            Status: WorkItemStatus.Running,
            Summary: "Inspect Python repo",
            Routing: null,
            AuthorizationState: AuthorizationState.None,
            EvidenceRefs: new List<string>(),
            CreatedAt: DateTimeOffset.UtcNow,
            UpdatedAt: DateTimeOffset.UtcNow);

        mock.Setup(c => c.StreamChatMessageAsync(
                It.IsAny<string>(),
                It.IsAny<string>(),
                It.IsAny<Action<string>>(),
                It.IsAny<ChatMode>(),
                It.IsAny<string?>(),
                It.IsAny<CancellationToken>()))
            .ReturnsAsync(new ConversationMessageResponse(
                Message: new ConversationMessage(
                    "msg_reply",
                    "conv_1",
                    "assistant",
                    "Started task task_456",
                    ChatMode.Task,
                    "llama3",
                    null,
                    new List<string> { "wi_123" },
                    DateTimeOffset.UtcNow),
                WorkItem: workItem));

        using var vm = new ChatViewModel(mock.Object);
        await vm.LoadConversationsAsync();

        vm.ComposerText = "Please inspect repo";
        await vm.SendMessageAsync();

        Assert.Single(vm.WorkItems);
        Assert.Equal("wi_123", vm.WorkItems[0].WorkItemId);
        Assert.Equal("task_456", vm.WorkItems[0].TargetId);
        Assert.Equal(WorkItemIntent.Task, vm.WorkItems[0].Intent);
    }

    [Fact]
    public void NavigateToWorkItem_RaisesEvent()
    {
        using var vm = new ChatViewModel(CreateDefaultConversationMock().Object);

        ConversationWorkItem? received = null;
        vm.WorkItemNavigationRequested += item => received = item;

        var target = new ConversationWorkItem(
            WorkItemId: "wi_789",
            ConversationId: "conv_1",
            SourceMessageId: "msg_1",
            Intent: WorkItemIntent.SkillImport,
            TargetModule: "skills",
            TargetId: "skill_git",
            Status: WorkItemStatus.Completed,
            Summary: "Import Git skill",
            Routing: null,
            AuthorizationState: AuthorizationState.None,
            EvidenceRefs: new List<string>(),
            CreatedAt: DateTimeOffset.UtcNow,
            UpdatedAt: DateTimeOffset.UtcNow);

        vm.NavigateToWorkItem(target);

        Assert.NotNull(received);
        Assert.Equal("wi_789", received!.WorkItemId);
        Assert.Equal(WorkItemIntent.SkillImport, received.Intent);
    }

    [Fact]
    public async Task ConversationSearchQuery_FiltersConversations()
    {
        var mock = CreateDefaultConversationMock();
        var conv1 = new Conversation("c1", "Python Script Debug", DateTimeOffset.UtcNow, DateTimeOffset.UtcNow, false, new(), new());
        var conv2 = new Conversation("c2", "Local AI Setup", DateTimeOffset.UtcNow, DateTimeOffset.UtcNow, false, new(), new());

        mock.Setup(c => c.ListConversationsAsync(It.IsAny<CancellationToken>()))
            .ReturnsAsync(new List<Conversation> { conv1, conv2 });
        mock.Setup(c => c.GetConversationAsync("c1", It.IsAny<CancellationToken>()))
            .ReturnsAsync(conv1);

        using var vm = new ChatViewModel(mock.Object);
        await vm.LoadConversationsAsync();

        Assert.Equal(2, vm.FilteredConversations.Count);

        vm.ConversationSearchQuery = "setup";
        Assert.Single(vm.FilteredConversations);
        Assert.Equal("c2", vm.FilteredConversations[0].ConversationId);

        vm.ConversationSearchQuery = string.Empty;
        Assert.Equal(2, vm.FilteredConversations.Count);
    }

    [Fact]
    public void ApplySuggestion_PopulatesComposerText()
    {
        using var vm = new ChatViewModel(CreateDefaultConversationMock().Object);
        Assert.True(vm.IsEmptyStateVisible);
        Assert.False(vm.HasTurns);

        vm.ApplySuggestion("Organize files in my workspace.");
        Assert.Equal("Organize files in my workspace.", vm.ComposerText);
    }

    [Fact]
    public void ChatTurnItem_PreservesRawMarkdownContent()
    {
        var msg = new ConversationMessage(
            MessageId: "m1",
            ConversationId: "c1",
            Role: "assistant",
            Content: "### Heading\n\nUse `dotnet test` with **care**.",
            Mode: ChatMode.Auto,
            Model: "qwen",
            Routing: null,
            WorkItemIds: new List<string>(),
            CreatedAt: DateTimeOffset.UtcNow);

        var turn = new ChatTurnItem(msg, null);
        Assert.True(turn.IsAssistantTurn);
        Assert.False(turn.IsUserTurn);
        Assert.Contains("### Heading", turn.RawContent);
        Assert.Contains("`dotnet test`", turn.RawContent);
        Assert.Contains("**care**", turn.RawContent);
    }

    [Fact]
    public void ChatTurnItem_DraftMcpWorkItem_ShowsInlineConfirmationCard()
    {
        var msg = new ConversationMessage(
            MessageId: "m2",
            ConversationId: "c1",
            Role: "assistant",
            Content: "Prepared MCP setup",
            Mode: ChatMode.Auto,
            Model: "qwen",
            Routing: null,
            WorkItemIds: new List<string> { "w_mcp" },
            CreatedAt: DateTimeOffset.UtcNow);
        var draft = new ConversationWorkItem(
            WorkItemId: "w_mcp",
            ConversationId: "c1",
            SourceMessageId: "m1",
            Intent: WorkItemIntent.McpOnboard,
            TargetModule: "mcp",
            TargetId: null,
            Status: WorkItemStatus.Draft,
            Summary: "MCP setup: stitch",
            Routing: null,
            AuthorizationState: AuthorizationState.ConfirmationNeeded,
            EvidenceRefs: new List<string>(),
            CreatedAt: DateTimeOffset.UtcNow,
            UpdatedAt: DateTimeOffset.UtcNow);

        var draftTurn = new ChatTurnItem(msg, draft);
        Assert.True(draftTurn.ShowConfirmAction);
        Assert.True(draftTurn.ShowInlineActionCard);
        Assert.False(draftTurn.ShowInlineProgress);
        Assert.Equal("MCP setup: stitch", draftTurn.InlineStatusLabel);

        var registered = draft with
        {
            TargetId = "stitch",
            Status = WorkItemStatus.Completed,
            AuthorizationState = AuthorizationState.ApprovalPending,
            ProgressLabel = "Registered in MCP (approve & connect)"
        };
        var registeredTurn = new ChatTurnItem(msg, registered);
        Assert.False(registeredTurn.ShowConfirmAction);
        Assert.True(registeredTurn.ShowOpenAction);
        Assert.True(registeredTurn.ShowInlineActionCard);
        Assert.Equal("Open MCP", registeredTurn.OpenActionButtonText);
    }

    [Fact]
    public void ChatTurnItem_ExtractsLiveAndCompletedThinking_ForChatAndWork()
    {
        var streamingMsg = new ConversationMessage(
            "m1", "c1", "assistant", "<think>Checking workspace files",
            ChatMode.AnswerOnly, "qwen", null, new(), DateTimeOffset.UtcNow);
        var streamingTurn = new ChatTurnItem(streamingMsg, null);
        Assert.True(streamingTurn.HasThinking);
        Assert.True(streamingTurn.IsThinkingActive);
        Assert.Equal("Checking workspace files", streamingTurn.ThinkingContent);
        Assert.False(streamingTurn.HasAnswerContent);
        Assert.Equal("Thinking...", streamingTurn.ThinkingHeader);

        var prefilledMsg = new ConversationMessage(
            "m2", "c1", "assistant", "Plan first.</think>\nFinal answer.",
            ChatMode.AnswerOnly, "qwen", null, new(), DateTimeOffset.UtcNow);
        var prefilledTurn = new ChatTurnItem(prefilledMsg, null);
        Assert.True(prefilledTurn.HasThinking);
        Assert.False(prefilledTurn.IsThinkingActive);
        Assert.Equal("Plan first.", prefilledTurn.ThinkingContent);
        Assert.Equal("Final answer.", prefilledTurn.AnswerContent);
        Assert.Equal("Thought process", prefilledTurn.ThinkingHeader);

        var workItem = new ConversationWorkItem(
            "wi_1", "c1", "m0", WorkItemIntent.Task, "tasks", "task_1",
            WorkItemStatus.Running, "Inspect repo",
            new Dictionary<string, object> { ["thinking_log"] = new List<string> { "Queued...", "Planning steps..." } },
            AuthorizationState.None, new(), DateTimeOffset.UtcNow, DateTimeOffset.UtcNow,
            ProgressPercent: 22, ProgressLabel: "Planning steps...");
        var workTurn = new ChatTurnItem(
            new ConversationMessage("m3", "c1", "assistant", "Working on Inspect repo...",
                ChatMode.Task, "qwen", null, new() { "wi_1" }, DateTimeOffset.UtcNow),
            workItem);
        Assert.True(workTurn.HasThinking);
        Assert.True(workTurn.IsThinkingActive);
        Assert.Contains("Planning steps...", workTurn.ThinkingContent);
        Assert.Equal("Thinking · Planning steps...", workTurn.ThinkingHeader);
    }

    [Fact]
    public async Task SendMessageAsync_AllowsConcurrentStreamsAcrossMultipleConversations()
    {
        var c1 = new Conversation("c1", "Conv 1", DateTimeOffset.UtcNow, DateTimeOffset.UtcNow, false, new(), new());
        var c2 = new Conversation("c2", "Conv 2", DateTimeOffset.UtcNow, DateTimeOffset.UtcNow, false, new(), new());
        var mock = CreateDefaultConversationMock();
        mock.Setup(c => c.GetConversationAsync("c1", It.IsAny<CancellationToken>())).ReturnsAsync(c1);
        mock.Setup(c => c.GetConversationAsync("c2", It.IsAny<CancellationToken>())).ReturnsAsync(c2);

        var inFlight = 0;
        var sawConcurrentExecution = false;
        var c1Started = new TaskCompletionSource<bool>();
        var c2Started = new TaskCompletionSource<bool>();
        var gate = new TaskCompletionSource<bool>();

        mock.Setup(c => c.StreamChatMessageAsync(
                It.IsAny<string>(),
                It.IsAny<string>(),
                It.IsAny<Action<string>>(),
                It.IsAny<ChatMode>(),
                It.IsAny<string?>(),
                It.IsAny<CancellationToken>()))
            .Returns(async (string convId, string _, Action<string> onToken, ChatMode mode, string? _, CancellationToken ct) =>
            {
                if (Interlocked.Increment(ref inFlight) >= 2)
                {
                    sawConcurrentExecution = true;
                }
                if (convId == "c1") c1Started.TrySetResult(true);
                if (convId == "c2") c2Started.TrySetResult(true);

                await gate.Task.WaitAsync(ct);
                Interlocked.Decrement(ref inFlight);

                onToken("ok");
                return new ConversationMessageResponse(
                    new ConversationMessage($"m_{convId}", convId, "assistant", "ok", mode, "qwen", null, new(), DateTimeOffset.UtcNow),
                    null,
                    convId);
            });

        using var vm = new ChatViewModel(mock.Object);
        vm.Conversations.Add(c1);
        vm.Conversations.Add(c2);

        await vm.SelectConversationAsync(c1);
        vm.ComposerText = "Hello C1";
        var task1 = vm.SendMessageAsync();
        await c1Started.Task;
        Assert.True(vm.IsSending);

        await vm.SelectConversationAsync(c2);
        Assert.False(vm.IsSending);

        vm.ComposerText = "Hello C2";
        var task2 = vm.SendMessageAsync();
        await c2Started.Task;
        Assert.True(vm.IsSending);

        gate.TrySetResult(true);
        await Task.WhenAll(task1, task2);

        Assert.False(vm.IsSending);
        Assert.True(sawConcurrentExecution);
    }
}
