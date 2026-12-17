using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Nexora.Desktop.Models;
using Nexora.Desktop.Services;

namespace Nexora.Desktop.ViewModels;

public partial class ChatViewModel : ViewModelBase, IDisposable
{
    private readonly IConversationApi _apiClient;
    private readonly ChatStreamingCoordinator _streaming;
    private readonly AsyncPollingController _workItemPoller = new();

    public ObservableCollection<Conversation> Conversations { get; } = new();
    public ObservableCollection<Conversation> FilteredConversations { get; } = new();
    public ObservableCollection<ConversationMessage> Messages { get; } = new();
    public ObservableCollection<ConversationWorkItem> WorkItems { get; } = new();
    public ObservableCollection<ChatTurnItem> Turns { get; } = new();

    [ObservableProperty]
    private string _conversationSearchQuery = string.Empty;

    [ObservableProperty]
    private Conversation? _currentConversation;

    [ObservableProperty]
    private string _composerText = string.Empty;

    [ObservableProperty]
    private ChatMode _selectedMode = ChatMode.Auto;

    [ObservableProperty]
    private string _selectedModelOverride = string.Empty;

    [ObservableProperty]
    private bool _isSending;

    public bool HasTurns => Turns.Count > 0;
    public bool IsEmptyStateVisible => Turns.Count == 0;

    public string SelectedModeTag
    {
        get => SelectedMode switch
        {
            ChatMode.AnswerOnly => "answer_only",
            ChatMode.Task => "task",
            ChatMode.Research => "research",
            ChatMode.DesktopVision => "desktop_vision",
            ChatMode.Schedule => "schedule",
            _ => "auto"
        };
        set
        {
            SelectedMode = value switch
            {
                "answer_only" => ChatMode.AnswerOnly,
                "task" => ChatMode.Task,
                "research" => ChatMode.Research,
                "desktop_vision" => ChatMode.DesktopVision,
                "schedule" => ChatMode.Schedule,
                _ => ChatMode.Auto
            };
            OnPropertyChanged();
            OnPropertyChanged(nameof(SelectedMode));
        }
    }

    public event Action<ConversationWorkItem>? WorkItemNavigationRequested;
    public event Action<ConversationWorkItem>? WorkItemConfirmed;
    public event Action? TurnCompleted;

    partial void OnConversationSearchQueryChanged(string value) => SyncFilteredConversations();
    partial void OnCurrentConversationChanged(Conversation? value) => RefreshIsSending();

    public ChatViewModel(IConversationApi apiClient)
    {
        _apiClient = apiClient ?? throw new ArgumentNullException(nameof(apiClient));
        _streaming = new ChatStreamingCoordinator(_apiClient);
        Conversations.CollectionChanged += (_, _) => SyncFilteredConversations();
        Turns.CollectionChanged += (_, _) =>
        {
            OnPropertyChanged(nameof(HasTurns));
            OnPropertyChanged(nameof(IsEmptyStateVisible));
        };
    }

    private void RefreshIsSending() => IsSending = _streaming.IsStreaming(CurrentConversation?.ConversationId);

    [RelayCommand]
    public void ApplySuggestion(string? promptText)
    {
        if (!string.IsNullOrWhiteSpace(promptText))
        {
            ComposerText = promptText;
        }
    }

    private void SyncFilteredConversations()
    {
        var query = ConversationSearchQuery?.Trim() ?? string.Empty;
        FilteredConversations.ReplaceAll(Conversations.Where(c =>
            string.IsNullOrEmpty(query) || c.Title.Contains(query, StringComparison.OrdinalIgnoreCase)));
    }

    [RelayCommand]
    public async Task LoadConversationsAsync()
    {
        try
        {
            Conversations.ReplaceAll(await _apiClient.ListConversationsAsync());
            if (CurrentConversation == null && Conversations.Count > 0)
            {
                await SelectConversationAsync(Conversations[0]);
            }
            else if (Conversations.Count == 0)
            {
                await NewConversationAsync();
            }
        }
        catch (Exception ex)
        {
            ErrorMessage = $"Failed loading conversations: {ex.Message}";
        }
    }

    [RelayCommand]
    public async Task SelectConversationAsync(Conversation? conversation)
    {
        if (conversation == null)
        {
            return;
        }

        _workItemPoller.Stop();
        try
        {
            var full = await _apiClient.GetConversationAsync(conversation.ConversationId);
            CurrentConversation = full;
            Messages.ReplaceAll(full.Messages);
            WorkItems.ReplaceAll(full.WorkItems);

            if (_streaming.TryGetActiveStream(conversation.ConversationId, out var activeStream))
            {
                if (!Messages.Any(m => m.Content == activeStream.UserTurn.Content
                    && m.Role == "user"
                    && m.CreatedAt >= activeStream.UserTurn.CreatedAt.AddSeconds(-2)))
                {
                    Messages.Add(activeStream.UserTurn);
                }
                Messages.Add(activeStream.StreamingMsg);
            }

            SyncTurns();
            RefreshIsSending();
            StartWorkItemPollingIfNeeded();
        }
        catch (Exception ex)
        {
            ErrorMessage = $"Failed loading transcript: {ex.Message}";
        }
    }

    [RelayCommand]
    public async Task NewConversationAsync()
    {
        _workItemPoller.Stop();
        try
        {
            var created = await _apiClient.CreateConversationAsync();
            Conversations.Insert(0, created);
            CurrentConversation = created;
            Messages.Clear();
            WorkItems.Clear();
            SyncTurns();
            RefreshIsSending();
        }
        catch (Exception ex)
        {
            ErrorMessage = $"Failed creating conversation: {ex.Message}";
        }
    }

    [RelayCommand]
    public async Task DeleteConversationAsync(Conversation? conversation)
    {
        if (conversation == null)
        {
            return;
        }

        try
        {
            var deleted = await _apiClient.DeleteConversationAsync(conversation.ConversationId);
            if (!deleted)
            {
                return;
            }

            Conversations.Remove(conversation);
            if (CurrentConversation?.ConversationId == conversation.ConversationId)
            {
                CurrentConversation = Conversations.FirstOrDefault();
                if (CurrentConversation != null)
                {
                    await SelectConversationAsync(CurrentConversation);
                }
                else
                {
                    await NewConversationAsync();
                }
            }
        }
        catch (Exception ex)
        {
            ErrorMessage = $"Failed deleting conversation: {ex.Message}";
        }
    }

    [RelayCommand(AllowConcurrentExecutions = true)]
    public async Task SendMessageAsync()
    {
        if (string.IsNullOrWhiteSpace(ComposerText))
        {
            return;
        }

        if (CurrentConversation == null)
        {
            await NewConversationAsync();
        }
        if (CurrentConversation == null)
        {
            return;
        }

        var targetConvId = CurrentConversation.ConversationId;
        if (_streaming.IsStreaming(targetConvId))
        {
            return;
        }

        var text = ComposerText.Trim();
        ComposerText = string.Empty;
        ErrorMessage = null;

        var modelOverride = string.IsNullOrWhiteSpace(SelectedModelOverride) ? null : SelectedModelOverride;
        var userTurn = new ConversationMessage(
            MessageId: $"temp_{Guid.NewGuid():N}",
            ConversationId: targetConvId,
            Role: "user",
            Content: text,
            Mode: SelectedMode,
            Model: modelOverride,
            Routing: null,
            WorkItemIds: new(),
            CreatedAt: DateTimeOffset.UtcNow);

        var streamingMsg = new ConversationMessage(
            MessageId: $"stream_{Guid.NewGuid():N}",
            ConversationId: targetConvId,
            Role: "assistant",
            Content: "...",
            Mode: SelectedMode,
            Model: modelOverride,
            Routing: null,
            WorkItemIds: new(),
            CreatedAt: DateTimeOffset.UtcNow);

        var streamState = _streaming.BeginStream(targetConvId, userTurn, streamingMsg);
        RefreshIsSending();

        Messages.Add(userTurn);
        Messages.Add(streamingMsg);
        var streamIndex = Messages.Count - 1;
        SyncTurns();

        try
        {
            var response = await _streaming.ExecuteStreamAsync(
                targetConvId,
                text,
                SelectedMode,
                modelOverride,
                streamState,
                _ => ApplyStreamingDeltaToUi(targetConvId, streamState.StreamingMsg, streamIndex));

            ApplyFinalResponseToUi(targetConvId, streamState, response);
            TurnCompleted?.Invoke();
        }
        catch (OperationCanceledException)
        {
            RemoveUnansweredPlaceholder(targetConvId, streamState);
        }
        catch (Exception ex)
        {
            RemoveUnansweredPlaceholder(targetConvId, streamState);
            ErrorMessage = $"Chat response failed: {ex.Message}";
        }
        finally
        {
            _streaming.EndStream(targetConvId, streamState);
            RefreshIsSending();
        }
    }

    private void ApplyStreamingDeltaToUi(string targetConvId, ConversationMessage updatedStream, int streamIndex)
    {
        if (CurrentConversation?.ConversationId != targetConvId)
        {
            return;
        }

        var idx = FindMessageIndex(updatedStream.MessageId);
        if (idx < 0 && streamIndex >= 0 && streamIndex < Messages.Count && Messages[streamIndex].MessageId == updatedStream.MessageId)
        {
            idx = streamIndex;
        }
        if (idx >= 0)
        {
            Messages[idx] = updatedStream;
            SyncTurns();
        }
    }

    private void ApplyFinalResponseToUi(
        string targetConvId,
        ChatStreamingCoordinator.ActiveStreamState streamState,
        ConversationMessageResponse response)
    {
        var isViewingTarget = CurrentConversation?.ConversationId == targetConvId;
        if (isViewingTarget)
        {
            var idx = FindMessageIndex(streamState.StreamingMsg.MessageId);
            if (idx >= 0)
            {
                Messages[idx] = response.Message;
            }
            else
            {
                Messages.Add(response.Message);
            }

            if (response.WorkItem != null)
            {
                var replaced = UpsertWorkItem(response.WorkItem);
                SyncTurns();
                StartWorkItemPollingIfNeeded();
                if (replaced && response.WorkItem.Status is not (WorkItemStatus.Draft or WorkItemStatus.Cancelled))
                {
                    WorkItemConfirmed?.Invoke(response.WorkItem);
                }
            }
            else
            {
                SyncTurns();
            }
        }

        PromoteConversationInSidebar(targetConvId, response);
    }

    private bool UpsertWorkItem(ConversationWorkItem workItem)
    {
        for (var i = 0; i < WorkItems.Count; i++)
        {
            if (WorkItems[i].WorkItemId == workItem.WorkItemId)
            {
                WorkItems[i] = workItem;
                return true;
            }
        }
        WorkItems.Add(workItem);
        return false;
    }

    private void PromoteConversationInSidebar(string targetConvId, ConversationMessageResponse response)
    {
        var targetConv = Conversations.FirstOrDefault(c => c.ConversationId == targetConvId);
        if (targetConv == null)
        {
            return;
        }

        var updatedTitle = !string.IsNullOrWhiteSpace(response.ConversationTitle)
            ? response.ConversationTitle
            : targetConv.Title;
        var updatedConv = targetConv with
        {
            Title = updatedTitle,
            UpdatedAt = response.Message.CreatedAt
        };
        if (CurrentConversation?.ConversationId == targetConvId)
        {
            CurrentConversation = updatedConv;
        }

        var existingIdx = Conversations.IndexOf(targetConv);
        if (existingIdx >= 0)
        {
            Conversations.RemoveAt(existingIdx);
        }
        Conversations.Insert(0, updatedConv);
    }

    private void RemoveUnansweredPlaceholder(string targetConvId, ChatStreamingCoordinator.ActiveStreamState streamState)
    {
        if (CurrentConversation?.ConversationId != targetConvId || !string.IsNullOrEmpty(streamState.Accumulated))
        {
            return;
        }

        var idx = FindMessageIndex(streamState.StreamingMsg.MessageId);
        if (idx >= 0)
        {
            Messages.RemoveAt(idx);
            SyncTurns();
        }
    }

    private int FindMessageIndex(string messageId)
    {
        for (var i = Messages.Count - 1; i >= 0; i--)
        {
            if (Messages[i].MessageId == messageId)
            {
                return i;
            }
        }
        return -1;
    }

    [RelayCommand]
    public Task CancelGenerationAsync() => _streaming.CancelAsync(CurrentConversation?.ConversationId);

    [RelayCommand]
    public void NavigateToWorkItem(ConversationWorkItem? item)
    {
        if (item != null)
        {
            WorkItemNavigationRequested?.Invoke(item);
        }
    }

    [RelayCommand]
    public Task ConfirmWorkItemAsync(ConversationWorkItem? item)
        => HandleWorkItemActionAsync(item, approved: true);

    [RelayCommand]
    public Task RejectWorkItemAsync(ConversationWorkItem? item)
        => HandleWorkItemActionAsync(item, approved: false);

    private async Task HandleWorkItemActionAsync(ConversationWorkItem? item, bool approved)
    {
        if (item == null || CurrentConversation == null)
        {
            return;
        }

        try
        {
            var resp = await _apiClient.ConfirmWorkItemAsync(
                CurrentConversation.ConversationId,
                item.WorkItemId,
                approved: approved);
            UpsertWorkItem(resp.WorkItem);
            if (resp.Message != null)
            {
                Messages.Add(resp.Message);
            }
            SyncTurns();
            StartWorkItemPollingIfNeeded();
            if (approved)
            {
                WorkItemConfirmed?.Invoke(resp.WorkItem);
            }
        }
        catch (Exception ex)
        {
            ErrorMessage = $"Work item action failed: {ex.Message}";
        }
    }

    private void StartWorkItemPollingIfNeeded()
    {
        var convId = CurrentConversation?.ConversationId;
        if (string.IsNullOrEmpty(convId) || !WorkItems.Any(w => w.ShowProgressBar))
        {
            _workItemPoller.Stop();
            return;
        }

        _workItemPoller.Stop();
        _workItemPoller.StartIfNotRunning(
            ct => PollWorkItemsOnceAsync(convId, ct),
            TimeSpan.FromMilliseconds(400));
    }

    private async Task<bool> PollWorkItemsOnceAsync(string conversationId, CancellationToken ct)
    {
        if (CurrentConversation?.ConversationId != conversationId)
        {
            return false;
        }

        try
        {
            var updated = await _apiClient.GetConversationAsync(conversationId, ct);
            if (updated == null || CurrentConversation?.ConversationId != conversationId)
            {
                return false;
            }

            SyncCollection(WorkItems, updated.WorkItems);
            SyncCollection(Messages, updated.Messages);
            SyncTurns();

            return WorkItems.Any(w => w.ShowProgressBar);
        }
        catch (OperationCanceledException)
        {
            return false;
        }
        catch
        {
            return false;
        }
    }

    private static void SyncCollection<T>(ObservableCollection<T> target, IReadOnlyList<T> source)
    {
        if (target.Count != source.Count)
        {
            target.ReplaceAll(source);
            return;
        }

        for (var i = 0; i < source.Count; i++)
        {
            if (!Equals(target[i], source[i]))
            {
                target[i] = source[i];
            }
        }
    }

    private void SyncTurns()
    {
        var workById = WorkItems
            .GroupBy(w => w.WorkItemId)
            .ToDictionary(g => g.Key, g => g.Last());

        ConversationWorkItem? ResolveWorkItem(ConversationMessage m)
        {
            if (m.WorkItemIds is { Count: > 0 } && workById.TryGetValue(m.WorkItemIds[^1], out var wi))
            {
                return wi;
            }
            return null;
        }

        if (Turns.Count == Messages.Count)
        {
            for (var i = 0; i < Messages.Count; i++)
            {
                var m = Messages[i];
                var linked = ResolveWorkItem(m);
                if (string.Equals(Turns[i].Role, m.Role, StringComparison.OrdinalIgnoreCase)
                    && (Turns[i].Message.MessageId == m.MessageId
                        || Turns[i].Message.MessageId.StartsWith("stream_", StringComparison.Ordinal)))
                {
                    Turns[i].Update(m, linked);
                }
                else
                {
                    Turns[i] = new ChatTurnItem(m, linked);
                }
            }
            return;
        }

        Turns.Clear();
        foreach (var m in Messages)
        {
            Turns.Add(new ChatTurnItem(m, ResolveWorkItem(m)));
        }
    }

    public void Dispose()
    {
        _workItemPoller.Dispose();
        _streaming.Dispose();
        GC.SuppressFinalize(this);
    }
}
