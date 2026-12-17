using System;
using System.Collections.Generic;
using System.IO;
using System.Net.Http;
using System.Net.Http.Json;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Nexora.Desktop.Models;

namespace Nexora.Desktop.Services;

public partial class NexoraApiClient
{
    // Tasks & Approvals

    public async Task<AgentTask> CreateTaskAsync(
        string prompt,
        string? profileId = null,
        string? executionMode = "auto",
        CancellationToken cancellationToken = default)
    {
        var body = await ApiHttpHelper.PostJsonAsync<TaskCreateRequest, TaskResponse>(
            _httpClient,
            "/api/agent/tasks",
            new TaskCreateRequest(Prompt: prompt, ModelProfileId: profileId, ExecutionMode: executionMode),
            cancellationToken);
        return body.Task;
    }

    public async Task<AgentTask> GetTaskAsync(string taskId, CancellationToken cancellationToken = default)
    {
        var body = await ApiHttpHelper.GetAsync<TaskResponse>(_httpClient, $"/api/agent/tasks/{taskId}", cancellationToken);
        return body.Task;
    }

    public async Task<IReadOnlyList<AgentTask>> ListTasksAsync(CancellationToken cancellationToken = default)
        => await ApiHttpHelper.GetListAsync<AgentTask>(_httpClient, "/api/agent/tasks", cancellationToken);

    public async Task<AgentTask> CancelTaskAsync(string taskId, CancellationToken cancellationToken = default)
    {
        var body = await ApiHttpHelper.PostEmptyAsync<TaskResponse>(_httpClient, $"/api/agent/tasks/{taskId}/cancel", cancellationToken);
        return body.Task;
    }

    public async Task<AgentTask> DecideApprovalAsync(
        string taskId,
        string approvalId,
        bool approved,
        CancellationToken cancellationToken = default)
    {
        var body = await ApiHttpHelper.PostJsonAsync<ApprovalDecisionRequest, TaskResponse>(
            _httpClient,
            $"/api/agent/tasks/{taskId}/approve",
            new ApprovalDecisionRequest(ApprovalId: approvalId, Approved: approved),
            cancellationToken);
        return body.Task;
    }

    // Conversations & SSE Streaming Chat

    public async Task<IReadOnlyList<Conversation>> ListConversationsAsync(CancellationToken cancellationToken = default)
    {
        var body = await ApiHttpHelper.GetOrDefaultAsync<ConversationListResponse>(_httpClient, "/api/conversations", cancellationToken);
        return body?.Conversations ?? new List<Conversation>();
    }

    public async Task<Conversation> CreateConversationAsync(string? title = null, CancellationToken cancellationToken = default)
    {
        var body = await ApiHttpHelper.PostJsonOrDefaultAsync<ConversationCreateRequest, ConversationResponse>(
            _httpClient,
            "/api/conversations",
            new ConversationCreateRequest(title),
            cancellationToken);
        return body?.Conversation ?? throw new InvalidOperationException("Failed to deserialize created conversation.");
    }

    public async Task<Conversation> GetConversationAsync(string conversationId, CancellationToken cancellationToken = default)
    {
        var body = await ApiHttpHelper.GetOrDefaultAsync<ConversationResponse>(
            _httpClient,
            $"/api/conversations/{Uri.EscapeDataString(conversationId)}",
            cancellationToken);
        return body?.Conversation ?? throw new InvalidOperationException("Failed to deserialize conversation.");
    }

    public Task<bool> DeleteConversationAsync(string conversationId, CancellationToken cancellationToken = default)
        => ApiHttpHelper.DeleteSuccessAsync(_httpClient, $"/api/conversations/{Uri.EscapeDataString(conversationId)}", cancellationToken);

    public async Task<ConversationMessageResponse> StreamChatMessageAsync(
        string conversationId,
        string content,
        Action<string> onToken,
        ChatMode mode = ChatMode.Auto,
        string? modelOverride = null,
        CancellationToken cancellationToken = default)
    {
        var payload = new ConversationMessageRequest(content, mode, modelOverride);
        using var req = new HttpRequestMessage(
            HttpMethod.Post,
            $"/api/conversations/{Uri.EscapeDataString(conversationId)}/messages/stream")
        {
            Content = JsonContent.Create(payload, options: ApiHttpHelper.JsonOptions)
        };
        using var response = await _httpClient.SendAsync(req, HttpCompletionOption.ResponseHeadersRead, cancellationToken);
        await ApiHttpHelper.EnsureSuccessAsync(response, cancellationToken);

        await using var stream = await response.Content.ReadAsStreamAsync(cancellationToken);
        using var reader = new StreamReader(stream);

        ConversationMessageResponse? finalResponse = null;
        while (await reader.ReadLineAsync(cancellationToken) is { } line)
        {
            cancellationToken.ThrowIfCancellationRequested();
            if (string.IsNullOrWhiteSpace(line) || !line.StartsWith("data:", StringComparison.Ordinal))
            {
                continue;
            }

            var json = line[5..].Trim();
            if (string.IsNullOrEmpty(json))
            {
                continue;
            }

            using var doc = JsonDocument.Parse(json);
            var root = doc.RootElement;
            var evtType = root.TryGetProperty("type", out var tProp) ? tProp.GetString() : null;
            if (evtType == "token")
            {
                var delta = root.TryGetProperty("delta", out var dProp) ? dProp.GetString() : null;
                if (!string.IsNullOrEmpty(delta))
                {
                    onToken?.Invoke(delta);
                }
            }
            else if (evtType == "error")
            {
                var err = root.TryGetProperty("error", out var eProp) ? eProp.GetString() : "Streaming error";
                throw new NexoraApiException(err ?? "Streaming error", "STREAM_ERROR", 500);
            }
            else if (evtType is "done" or "cancelled")
            {
                finalResponse = JsonSerializer.Deserialize<ConversationMessageResponse>(json, ApiHttpHelper.JsonOptions);
            }
        }

        return finalResponse ?? throw new InvalidOperationException("Streaming response ended without a final message.");
    }

    public Task<bool> CancelChatGenerationAsync(string conversationId, CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostEmptySuccessAsync(
            _httpClient,
            $"/api/conversations/{Uri.EscapeDataString(conversationId)}/cancel",
            cancellationToken);

    public async Task<WorkItemActionResponse> ConfirmWorkItemAsync(
        string conversationId,
        string workItemId,
        bool approved = true,
        Dictionary<string, object>? payload = null,
        CancellationToken cancellationToken = default)
    {
        var body = await ApiHttpHelper.PostJsonOrDefaultAsync<WorkItemActionRequest, WorkItemActionResponse>(
            _httpClient,
            $"/api/conversations/{Uri.EscapeDataString(conversationId)}/work-items/{Uri.EscapeDataString(workItemId)}/confirm",
            new WorkItemActionRequest(approved, payload),
            cancellationToken);
        return body ?? throw new InvalidOperationException("Failed to deserialize work-item action response.");
    }
}
