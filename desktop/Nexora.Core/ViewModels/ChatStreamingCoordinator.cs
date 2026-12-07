using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;
using Nexora.Desktop.Models;
using Nexora.Desktop.Services;

namespace Nexora.Desktop.ViewModels;

/// <summary>
/// Tracks per-conversation SSE chat streams and handles stream start/token updates/cancellation safely.
/// </summary>
internal sealed class ChatStreamingCoordinator : IDisposable
{
    public sealed class ActiveStreamState
    {
        public required CancellationTokenSource Cts { get; init; }
        public required ConversationMessage UserTurn { get; set; }
        public required ConversationMessage StreamingMsg { get; set; }
        public string Accumulated { get; set; } = string.Empty;
    }

    private readonly IConversationApi _api;
    private readonly Dictionary<string, ActiveStreamState> _activeStreams = new();

    public ChatStreamingCoordinator(IConversationApi api)
    {
        _api = api ?? throw new ArgumentNullException(nameof(api));
    }

    public bool IsStreaming(string? conversationId)
        => !string.IsNullOrEmpty(conversationId) && _activeStreams.ContainsKey(conversationId);

    public bool TryGetActiveStream(string conversationId, out ActiveStreamState state)
        => _activeStreams.TryGetValue(conversationId, out state!);

    public ActiveStreamState BeginStream(string conversationId, ConversationMessage userTurn, ConversationMessage streamingMsg)
    {
        var state = new ActiveStreamState
        {
            Cts = new CancellationTokenSource(),
            UserTurn = userTurn,
            StreamingMsg = streamingMsg,
        };
        _activeStreams[conversationId] = state;
        return state;
    }

    public Task<ConversationMessageResponse> ExecuteStreamAsync(
        string conversationId,
        string prompt,
        ChatMode mode,
        string? modelOverride,
        ActiveStreamState state,
        Action<string> onToken)
        => _api.StreamChatMessageAsync(
            conversationId,
            prompt,
            delta =>
            {
                state.Accumulated += delta;
                state.StreamingMsg = state.StreamingMsg with { Content = state.Accumulated };
                onToken(delta);
            },
            mode,
            modelOverride,
            state.Cts.Token);

    public async Task CancelAsync(string? conversationId)
    {
        if (string.IsNullOrEmpty(conversationId) || !_activeStreams.TryGetValue(conversationId, out var state))
        {
            return;
        }

        try
        {
            await _api.CancelChatGenerationAsync(conversationId);
        }
        catch
        {
            // Ignore network errors when cancelling; local CTS still cancels stream read
        }

        try
        {
            state.Cts.Cancel();
        }
        catch (ObjectDisposedException)
        {
            // Already completed
        }
    }

    public void EndStream(string conversationId, ActiveStreamState state)
    {
        _activeStreams.Remove(conversationId);
        state.Cts.Dispose();
    }

    public void Dispose()
    {
        foreach (var state in _activeStreams.Values)
        {
            try
            {
                state.Cts.Cancel();
            }
            catch (ObjectDisposedException)
            {
                // Ignore
            }
            state.Cts.Dispose();
        }
        _activeStreams.Clear();
    }
}
