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

public partial class ChatViewModel : ObservableObject
{
    private readonly INexoraApiClient _apiClient;
    private CancellationTokenSource? _workItemPollCts;
    private readonly Dictionary<string, ActiveStreamState> _activeStreams = new();

    private sealed class ActiveStreamState
    {
        public required CancellationTokenSource Cts { get; init; }
        public required ConversationMessage UserTurn { get; set; }
        public required ConversationMessage StreamingMsg { get; set; }
        public string Accumulated { get; set; } = string.Empty;
    }

    public ObservableCollection<Conversation> Conversations { get; } = new();
    public ObservableCollection<Conversation> FilteredConversations { get; } = new();
    public ObservableCollection<ConversationMessage> Messages { get; } = new();
    public ObservableCollection<ConversationWorkItem> WorkItems { get; } = new();
    public ObservableCollection<ChatTurnItem> Turns { get; } = new();

    [ObservableProperty]
    private string _conversationSearchQuery = string.Empty;

    partial void OnConversationSearchQueryChanged(string value) => SyncFilteredConversations();

    public bool HasTurns => Turns.Count > 0;
    public bool IsEmptyStateVisible => Turns.Count == 0;

    [ObservableProperty]
    private Conversation? _currentConversation;

    partial void OnCurrentConversationChanged(Conversation? value) => RefreshIsSending();

    [ObservableProperty]
    private string _composerText = string.Empty;

    [ObservableProperty]
    private ChatMode _selectedMode = ChatMode.Auto;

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

    [ObservableProperty]
    private string _selectedModelOverride = string.Empty;

    [ObservableProperty]
    private bool _isSending;

    private void RefreshIsSending()
    {
        var convId = CurrentConversation?.ConversationId;
        IsSending = !string.IsNullOrEmpty(convId) && _activeStreams.ContainsKey(convId);
    }

    [ObservableProperty]
    private string? _errorMessage;

    public event Action<ConversationWorkItem>? WorkItemNavigationRequested;
    public event Action<ConversationWorkItem>? WorkItemConfirmed;
    public event Action? TurnCompleted;

    public ChatViewModel(INexoraApiClient apiClient)
    {
        _apiClient = apiClient ?? throw new ArgumentNullException(nameof(apiClient));
        Conversations.CollectionChanged += (_, _) => SyncFilteredConversations();
        Turns.CollectionChanged += (_, _) =>
        {
            OnPropertyChanged(nameof(HasTurns));
            OnPropertyChanged(nameof(IsEmptyStateVisible));
        };
    }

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
        FilteredConversations.Clear();
        foreach (var conv in Conversations)
        {
            if (string.IsNullOrEmpty(query)
                || conv.Title.Contains(query, StringComparison.OrdinalIgnoreCase))
            {
                FilteredConversations.Add(conv);
            }
        }
    }

    [RelayCommand]
    public async Task LoadConversationsAsync()
    {
        try
        {
            var list = await _apiClient.ListConversationsAsync();
            Conversations.Clear();
            foreach (var conv in list)
            {
                Conversations.Add(conv);
            }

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
        if (conversation == null) return;
        StopWorkItemPolling();
        try
        {
            var full = await _apiClient.GetConversationAsync(conversation.ConversationId);
            CurrentConversation = full;
            Messages.Clear();
            foreach (var m in full.Messages)
            {
                Messages.Add(m);
            }
            WorkItems.Clear();
            foreach (var w in full.WorkItems)
            {
                WorkItems.Add(w);
            }
            if (_activeStreams.TryGetValue(conversation.ConversationId, out var activeStream))
            {
                if (!Messages.Any(m => m.Content == activeStream.UserTurn.Content && m.Role == "user" && m.CreatedAt >= activeStream.UserTurn.CreatedAt.AddSeconds(-2)))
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
        StopWorkItemPolling();
        try
        {
            var newConv = await _apiClient.CreateConversationAsync();
            Conversations.Insert(0, newConv);
            CurrentConversation = newConv;
            Messages.Clear();
            WorkItems.Clear();
            Turns.Clear();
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
        if (conversation == null) return;
        try
        {
            await _apiClient.DeleteConversationAsync(conversation.ConversationId);
            Conversations.Remove(conversation);
            if (CurrentConversation?.ConversationId == conversation.ConversationId)
            {
                if (Conversations.Count > 0)
                {
                    await SelectConversationAsync(Conversations[0]);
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

        if (CurrentConversation == null) return;

        var targetConvId = CurrentConversation.ConversationId;
        if (_activeStreams.ContainsKey(targetConvId))
        {
            return;
        }

        var text = ComposerText.Trim();
        ComposerText = string.Empty;
        ErrorMessage = null;

        var cts = new CancellationTokenSource();
        var genToken = cts.Token;

        // Optimistically add user turn
        var userTurn = new ConversationMessage(
            MessageId: $"temp_{Guid.NewGuid():N}",
            ConversationId: targetConvId,
            Role: "user",
            Content: text,
            Mode: SelectedMode,
            Model: string.IsNullOrWhiteSpace(SelectedModelOverride) ? null : SelectedModelOverride,
            Routing: null,
            WorkItemIds: new(),
            CreatedAt: DateTimeOffset.UtcNow
        );

        var streamingMsg = new ConversationMessage(
            MessageId: $"stream_{Guid.NewGuid():N}",
            ConversationId: targetConvId,
            Role: "assistant",
            Content: "...",
            Mode: SelectedMode,
            Model: string.IsNullOrWhiteSpace(SelectedModelOverride) ? null : SelectedModelOverride,
            Routing: null,
            WorkItemIds: new(),
            CreatedAt: DateTimeOffset.UtcNow
        );

        var streamState = new ActiveStreamState
        {
            Cts = cts,
            UserTurn = userTurn,
            StreamingMsg = streamingMsg,
        };
        _activeStreams[targetConvId] = streamState;
        RefreshIsSending();

        Messages.Add(userTurn);
        Messages.Add(streamingMsg);
        var streamIndex = Messages.Count - 1;
        SyncTurns();

        try
        {
            var overrideModel = string.IsNullOrWhiteSpace(SelectedModelOverride) ? null : SelectedModelOverride;
            var response = await _apiClient.StreamChatMessageAsync(
                targetConvId,
                text,
                delta =>
                {
                    streamState.Accumulated += delta;
                    var updatedStream = streamState.StreamingMsg with { Content = streamState.Accumulated };
                    streamState.StreamingMsg = updatedStream;
                    if (CurrentConversation?.ConversationId == targetConvId)
                    {
                        var idx = Messages.IndexOf(Messages.LastOrDefault(m => m.MessageId == updatedStream.MessageId) ?? updatedStream);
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
                },
                SelectedMode,
                overrideModel,
                genToken
            );

            var isViewingTarget = CurrentConversation?.ConversationId == targetConvId;
            if (isViewingTarget)
            {
                var idx = -1;
                for (var i = Messages.Count - 1; i >= 0; i--)
                {
                    if (Messages[i].MessageId == streamState.StreamingMsg.MessageId)
                    {
                        idx = i;
                        break;
                    }
                }
                if (idx >= 0)
                {
                    Messages[idx] = response.Message;
                }
                else
                {
                    Messages.Add(response.Message);
                }
            }

            if (response.WorkItem != null)
            {
                if (isViewingTarget)
                {
                    var replaced = false;
                    for (var i = 0; i < WorkItems.Count; i++)
                    {
                        if (WorkItems[i].WorkItemId == response.WorkItem.WorkItemId)
                        {
                            WorkItems[i] = response.WorkItem;
                            replaced = true;
                            break;
                        }
                    }
                    if (!replaced)
                    {
                        WorkItems.Add(response.WorkItem);
                    }
                    SyncTurns();
                    StartWorkItemPollingIfNeeded();
                    if (replaced && response.WorkItem.Status != WorkItemStatus.Draft
                        && response.WorkItem.Status != WorkItemStatus.Cancelled)
                    {
                        WorkItemConfirmed?.Invoke(response.WorkItem);
                    }
                }
            }
            else if (isViewingTarget)
            {
                SyncTurns();
            }

            var targetConv = Conversations.FirstOrDefault(c => c.ConversationId == targetConvId);
            if (targetConv != null)
            {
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

                var existingIdx = -1;
                for (var i = 0; i < Conversations.Count; i++)
                {
                    if (Conversations[i].ConversationId == updatedConv.ConversationId)
                    {
                        existingIdx = i;
                        break;
                    }
                }
                if (existingIdx >= 0)
                {
                    Conversations.RemoveAt(existingIdx);
                }
                Conversations.Insert(0, updatedConv);
            }
            TurnCompleted?.Invoke();
        }
        catch (OperationCanceledException)
        {
            if (CurrentConversation?.ConversationId == targetConvId
                && string.IsNullOrEmpty(streamState.Accumulated))
            {
                var idx = Messages.ToList().FindIndex(m => m.MessageId == streamState.StreamingMsg.MessageId);
                if (idx >= 0)
                {
                    Messages.RemoveAt(idx);
                    SyncTurns();
                }
            }
        }
        catch (Exception ex)
        {
            if (CurrentConversation?.ConversationId == targetConvId
                && string.IsNullOrEmpty(streamState.Accumulated))
            {
                var idx = Messages.ToList().FindIndex(m => m.MessageId == streamState.StreamingMsg.MessageId);
                if (idx >= 0)
                {
                    Messages.RemoveAt(idx);
                    SyncTurns();
                }
            }
            ErrorMessage = $"Chat response failed: {ex.Message}";
        }
        finally
        {
            _activeStreams.Remove(targetConvId);
            cts.Dispose();
            RefreshIsSending();
        }
    }

    [RelayCommand]
    public async Task CancelGenerationAsync()
    {
        var targetConvId = CurrentConversation?.ConversationId;
        if (string.IsNullOrEmpty(targetConvId) || !_activeStreams.TryGetValue(targetConvId, out var state))
        {
            return;
        }
        try
        {
            await _apiClient.CancelChatGenerationAsync(targetConvId);
        }
        catch
        {
            // Ignore network errors when cancelling; local CTS still cancels stream read
        }
        state.Cts.Cancel();
    }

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
                approved: approved
            );
            for (var i = 0; i < WorkItems.Count; i++)
            {
                if (WorkItems[i].WorkItemId == resp.WorkItem.WorkItemId)
                {
                    WorkItems[i] = resp.WorkItem;
                    break;
                }
            }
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

    private void StopWorkItemPolling()
    {
        _workItemPollCts?.Cancel();
        _workItemPollCts?.Dispose();
        _workItemPollCts = null;
    }

    private void StartWorkItemPollingIfNeeded()
    {
        var convId = CurrentConversation?.ConversationId;
        if (string.IsNullOrEmpty(convId) || !WorkItems.Any(w => w.ShowProgressBar))
        {
            StopWorkItemPolling();
            return;
        }

        StopWorkItemPolling();
        var cts = new CancellationTokenSource();
        _workItemPollCts = cts;
        _ = PollActiveWorkItemsAsync(convId, cts.Token);
    }

    private async Task PollActiveWorkItemsAsync(string conversationId, CancellationToken ct)
    {
        try
        {
            while (!ct.IsCancellationRequested)
            {
                await Task.Delay(400, ct);
                if (CurrentConversation?.ConversationId != conversationId)
                {
                    break;
                }

                var updated = await _apiClient.GetConversationAsync(conversationId, ct);
                if (updated == null || CurrentConversation?.ConversationId != conversationId)
                {
                    break;
                }

                if (WorkItems.Count == updated.WorkItems.Count)
                {
                    for (var i = 0; i < updated.WorkItems.Count; i++)
                    {
                        if (!Equals(WorkItems[i], updated.WorkItems[i]))
                        {
                            WorkItems[i] = updated.WorkItems[i];
                        }
                    }
                }
                else
                {
                    WorkItems.Clear();
                    foreach (var wi in updated.WorkItems)
                    {
                        WorkItems.Add(wi);
                    }
                }

                if (Messages.Count == updated.Messages.Count)
                {
                    for (var i = 0; i < updated.Messages.Count; i++)
                    {
                        if (!Equals(Messages[i], updated.Messages[i]))
                        {
                            Messages[i] = updated.Messages[i];
                        }
                    }
                }
                else
                {
                    Messages.Clear();
                    foreach (var msg in updated.Messages)
                    {
                        Messages.Add(msg);
                    }
                }

                SyncTurns();

                if (!WorkItems.Any(w => w.ShowProgressBar))
                {
                    break;
                }
            }
        }
        catch (OperationCanceledException)
        {
            // Expected on view/conversation switch
        }
        catch
        {
            // Ignore transient polling failures
        }
    }

    private void SyncTurns()
    {
        var workById = WorkItems
            .GroupBy(w => w.WorkItemId)
            .ToDictionary(g => g.Key, g => g.Last());

        if (Turns.Count == Messages.Count)
        {
            for (var i = 0; i < Messages.Count; i++)
            {
                var m = Messages[i];
                ConversationWorkItem? linked = null;
                if (m.WorkItemIds != null && m.WorkItemIds.Count > 0)
                {
                    var id = m.WorkItemIds[^1];
                    workById.TryGetValue(id, out linked);
                }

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
            ConversationWorkItem? linked = null;
            if (m.WorkItemIds != null && m.WorkItemIds.Count > 0)
            {
                var id = m.WorkItemIds[^1];
                workById.TryGetValue(id, out linked);
            }
            Turns.Add(new ChatTurnItem(m, linked));
        }
    }
}
