using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using CommunityToolkit.Mvvm.ComponentModel;

namespace Nexora.Desktop.Models;

[JsonConverter(typeof(JsonStringEnumConverter))]
public enum ChatMode
{
    [JsonPropertyName("auto")]
    Auto,
    [JsonPropertyName("answer_only")]
    AnswerOnly,
    [JsonPropertyName("task")]
    Task,
    [JsonPropertyName("research")]
    Research,
    [JsonPropertyName("desktop_vision")]
    DesktopVision,
    [JsonPropertyName("schedule")]
    Schedule
}

[JsonConverter(typeof(JsonStringEnumConverter))]
public enum WorkItemIntent
{
    [JsonPropertyName("answer")]
    Answer,
    [JsonPropertyName("task")]
    Task,
    [JsonPropertyName("research")]
    Research,
    [JsonPropertyName("skill_import")]
    SkillImport,
    [JsonPropertyName("mcp_onboard")]
    McpOnboard,
    [JsonPropertyName("desktop_vision")]
    DesktopVision,
    [JsonPropertyName("schedule")]
    Schedule
}

[JsonConverter(typeof(JsonStringEnumConverter))]
public enum WorkItemStatus
{
    [JsonPropertyName("draft")]
    Draft,
    [JsonPropertyName("awaiting_confirmation")]
    AwaitingConfirmation,
    [JsonPropertyName("running")]
    Running,
    [JsonPropertyName("waiting_approval")]
    WaitingApproval,
    [JsonPropertyName("completed")]
    Completed,
    [JsonPropertyName("failed")]
    Failed,
    [JsonPropertyName("cancelled")]
    Cancelled
}

[JsonConverter(typeof(JsonStringEnumConverter))]
public enum AuthorizationState
{
    [JsonPropertyName("none")]
    None,
    [JsonPropertyName("confirmation_needed")]
    ConfirmationNeeded,
    [JsonPropertyName("approval_pending")]
    ApprovalPending,
    [JsonPropertyName("approved")]
    Approved,
    [JsonPropertyName("rejected")]
    Rejected,
    [JsonPropertyName("expired")]
    Expired
}

public record ConversationWorkItem(
    [property: JsonPropertyName("work_item_id")] string WorkItemId,
    [property: JsonPropertyName("conversation_id")] string ConversationId,
    [property: JsonPropertyName("source_message_id")] string SourceMessageId,
    [property: JsonPropertyName("intent")] WorkItemIntent Intent,
    [property: JsonPropertyName("target_module")] string TargetModule,
    [property: JsonPropertyName("target_id")] string? TargetId,
    [property: JsonPropertyName("status")] WorkItemStatus Status,
    [property: JsonPropertyName("summary")] string Summary,
    [property: JsonPropertyName("routing")] Dictionary<string, object>? Routing,
    [property: JsonPropertyName("authorization_state")] AuthorizationState AuthorizationState,
    [property: JsonPropertyName("evidence_refs")] List<string> EvidenceRefs,
    [property: JsonPropertyName("created_at")] DateTimeOffset CreatedAt,
    [property: JsonPropertyName("updated_at")] DateTimeOffset UpdatedAt,
    [property: JsonPropertyName("progress_percent")] int ProgressPercent = 0,
    [property: JsonPropertyName("progress_label")] string? ProgressLabel = null,
    [property: JsonPropertyName("result_summary")] string? ResultSummary = null
)
{
    public bool IsInProgress => Status is WorkItemStatus.Draft or WorkItemStatus.AwaitingConfirmation or WorkItemStatus.Running or WorkItemStatus.WaitingApproval;
    public bool ShowProgressBar => !string.IsNullOrEmpty(TargetId) && IsInProgress;
    public string ProgressDisplay => string.IsNullOrWhiteSpace(ProgressLabel)
        ? $"{ProgressPercent}%"
        : $"{ProgressLabel} ({ProgressPercent}%)";
    public bool HasResultSummary => !string.IsNullOrWhiteSpace(ResultSummary);
}

public record ConversationMessage(
    [property: JsonPropertyName("message_id")] string MessageId,
    [property: JsonPropertyName("conversation_id")] string ConversationId,
    [property: JsonPropertyName("role")] string Role,
    [property: JsonPropertyName("content")] string Content,
    [property: JsonPropertyName("mode")] ChatMode Mode,
    [property: JsonPropertyName("model")] string? Model,
    [property: JsonPropertyName("routing")] Dictionary<string, object>? Routing,
    [property: JsonPropertyName("work_item_ids")] List<string> WorkItemIds,
    [property: JsonPropertyName("created_at")] DateTimeOffset CreatedAt
);

public sealed class ChatTurnItem : ObservableObject
{
    public ConversationMessage Message { get; private set; }
    public ConversationWorkItem? LinkedWorkItem { get; private set; }
    private (string Thinking, string Answer, bool IsThinkingActive)? _cachedParsed;

    public ChatTurnItem(ConversationMessage message, ConversationWorkItem? linkedWorkItem)
    {
        Message = message;
        LinkedWorkItem = linkedWorkItem;
    }

    public void Update(ConversationMessage message, ConversationWorkItem? linkedWorkItem)
    {
        if (Equals(Message, message) && Equals(LinkedWorkItem, linkedWorkItem))
        {
            return;
        }
        Message = message;
        LinkedWorkItem = linkedWorkItem;
        _cachedParsed = null;
        OnPropertyChanged(string.Empty);
    }
    public string Role => Message.Role;
    public string? Model => Message.Model;
    public DateTimeOffset CreatedAt => Message.CreatedAt;
    public bool IsUserTurn => string.Equals(Role, "user", StringComparison.OrdinalIgnoreCase);
    public bool IsAssistantTurn => !IsUserTurn;
    public string RoleLabel => IsUserTurn ? "You" : "Nexora";
    public string FormattedTimestamp => CreatedAt.ToLocalTime().ToString("HH:mm");

    public string RawContent
    {
        get
        {
            var text = (LinkedWorkItem?.HasResultSummary == true && !LinkedWorkItem.IsInProgress)
                ? LinkedWorkItem.ResultSummary!
                : Message.Content;
            return text?.Trim() ?? string.Empty;
        }
    }

    public string ThinkingContent => ExtractThinkingAndAnswer().Thinking;
    public string AnswerContent => ExtractThinkingAndAnswer().Answer;
    public bool HasThinking => !string.IsNullOrWhiteSpace(ThinkingContent);
    public bool HasAnswerContent => !string.IsNullOrWhiteSpace(AnswerContent);
    public bool IsThinkingActive => ExtractThinkingAndAnswer().IsThinkingActive
        || (LinkedWorkItem?.IsInProgress == true);

    public string ThinkingHeader => IsThinkingActive
        ? (LinkedWorkItem?.IsInProgress == true && !string.IsNullOrWhiteSpace(LinkedWorkItem.ProgressLabel)
            ? $"Thinking · {LinkedWorkItem.ProgressLabel}"
            : "Thinking...")
        : (LinkedWorkItem != null ? "Work process" : "Thought process");

    public string DisplayContent => CleanPlainText(AnswerContent);

    private (string Thinking, string Answer, bool IsThinkingActive) ExtractThinkingAndAnswer()
    {
        if (_cachedParsed.HasValue)
        {
            return _cachedParsed.Value;
        }
        var raw = RawContent;
        var thinkingParts = new List<string>();
        var answerBuilder = new StringBuilder();
        var isThinkingActive = false;

        if (!string.IsNullOrEmpty(raw))
        {
            const string openTag = "<think>";
            const string closeTag = "</think>";

            var firstOpen = raw.IndexOf(openTag, StringComparison.OrdinalIgnoreCase);
            var firstClose = raw.IndexOf(closeTag, StringComparison.OrdinalIgnoreCase);

            // Case C: chat template pre-filled <think> in prompt, so model output starts inside thinking and emits </think>.
            if (firstClose >= 0 && (firstOpen < 0 || firstClose < firstOpen))
            {
                var pre = raw[..firstClose].Trim();
                if (!string.IsNullOrEmpty(pre))
                {
                    thinkingParts.Add(pre);
                }
                raw = raw[(firstClose + closeTag.Length)..];
            }

            var idx = 0;
            while (idx < raw.Length)
            {
                var openIdx = raw.IndexOf(openTag, idx, StringComparison.OrdinalIgnoreCase);
                if (openIdx < 0)
                {
                    answerBuilder.Append(raw[idx..]);
                    break;
                }

                if (openIdx > idx)
                {
                    answerBuilder.Append(raw[idx..openIdx]);
                }

                var contentStart = openIdx + openTag.Length;
                var closeIdx = raw.IndexOf(closeTag, contentStart, StringComparison.OrdinalIgnoreCase);
                if (closeIdx < 0)
                {
                    // Unclosed <think> while streaming
                    var partial = raw[contentStart..].Trim();
                    if (!string.IsNullOrEmpty(partial))
                    {
                        thinkingParts.Add(partial);
                    }
                    isThinkingActive = true;
                    break;
                }

                var block = raw[contentStart..closeIdx].Trim();
                if (!string.IsNullOrEmpty(block))
                {
                    thinkingParts.Add(block);
                }
                idx = closeIdx + closeTag.Length;
            }
        }

        if (LinkedWorkItem != null)
        {
            var liveThought = ExtractWorkLiveThinking(LinkedWorkItem);
            if (!string.IsNullOrWhiteSpace(liveThought))
            {
                thinkingParts.Add(liveThought);
            }

            var workSteps = ExtractWorkThinkingSteps(LinkedWorkItem);
            if (workSteps.Count > 0)
            {
                thinkingParts.Add(string.Join("\n", workSteps));
            }
            else if (LinkedWorkItem.IsInProgress && !string.IsNullOrWhiteSpace(LinkedWorkItem.ProgressLabel))
            {
                thinkingParts.Add($"• {LinkedWorkItem.ProgressLabel}");
            }
        }

        var thinking = string.Join("\n\n", thinkingParts.Where(p => !string.IsNullOrWhiteSpace(p))).Trim();
        var answer = answerBuilder.ToString().Trim();
        if (answer == "..." && !string.IsNullOrEmpty(thinking))
        {
            answer = string.Empty;
        }

        var result = (thinking, answer, isThinkingActive);
        _cachedParsed = result;
        return result;
    }

    private static string ExtractWorkLiveThinking(ConversationWorkItem workItem)
    {
        if (workItem.Routing != null && workItem.Routing.TryGetValue("live_thinking", out var raw) && raw != null)
        {
            if (raw is JsonElement el && el.ValueKind == JsonValueKind.String)
            {
                return el.GetString()?.Trim() ?? string.Empty;
            }
            return raw.ToString()?.Trim() ?? string.Empty;
        }
        return string.Empty;
    }

    private static List<string> ExtractWorkThinkingSteps(ConversationWorkItem workItem)
    {
        var steps = new List<string>();
        if (workItem.Routing != null && workItem.Routing.TryGetValue("thinking_log", out var rawLog) && rawLog != null)
        {
            if (rawLog is JsonElement el && el.ValueKind == JsonValueKind.Array)
            {
                foreach (var item in el.EnumerateArray())
                {
                    var s = item.GetString()?.Trim();
                    if (!string.IsNullOrWhiteSpace(s))
                    {
                        steps.Add(s);
                    }
                }
            }
            else if (rawLog is IEnumerable<object> enumerable)
            {
                foreach (var obj in enumerable)
                {
                    var s = obj?.ToString()?.Trim();
                    if (!string.IsNullOrWhiteSpace(s))
                    {
                        steps.Add(s);
                    }
                }
            }
        }
        return steps;
    }

    public bool ShowInlineProgress => LinkedWorkItem?.ShowProgressBar == true;
    public bool ShowConfirmAction => LinkedWorkItem != null
        && LinkedWorkItem.Status == WorkItemStatus.Draft
        && LinkedWorkItem.AuthorizationState == AuthorizationState.ConfirmationNeeded;
    public bool ShowOpenAction => LinkedWorkItem != null && (
        LinkedWorkItem.Status == WorkItemStatus.WaitingApproval
        || (LinkedWorkItem.Status == WorkItemStatus.AwaitingConfirmation && !ShowConfirmAction)
        || (LinkedWorkItem.Intent == WorkItemIntent.McpOnboard
            && LinkedWorkItem.AuthorizationState == AuthorizationState.ApprovalPending));
    public bool ShowInlineActionCard => ShowInlineProgress || ShowConfirmAction || ShowOpenAction;

    public string InlineStatusLabel => ShowConfirmAction
        ? (string.IsNullOrWhiteSpace(LinkedWorkItem?.ProgressLabel)
            ? (LinkedWorkItem?.Summary ?? "Review and confirm")
            : LinkedWorkItem.ProgressLabel!)
        : (ShowOpenAction
            ? (LinkedWorkItem?.ProgressLabel ?? "Open workspace")
            : (LinkedWorkItem?.ProgressLabel ?? "Executing"));

    public string OpenActionButtonText => LinkedWorkItem?.Intent switch
    {
        WorkItemIntent.McpOnboard => "Open MCP",
        WorkItemIntent.SkillImport => "Open Skills",
        WorkItemIntent.Schedule => "Open Schedule",
        _ => "Review approval"
    };

    private static string CleanPlainText(string raw)
    {
        if (string.IsNullOrWhiteSpace(raw)) return string.Empty;
        return raw.Replace("**", string.Empty).Replace("`", string.Empty).Trim();
    }
}

public record ConversationEvent(
    [property: JsonPropertyName("event_id")] string EventId,
    [property: JsonPropertyName("conversation_id")] string ConversationId,
    [property: JsonPropertyName("work_item_id")] string? WorkItemId,
    [property: JsonPropertyName("event_type")] string EventType,
    [property: JsonPropertyName("payload")] Dictionary<string, object> Payload,
    [property: JsonPropertyName("timestamp")] DateTimeOffset Timestamp
);

public record Conversation(
    [property: JsonPropertyName("conversation_id")] string ConversationId,
    [property: JsonPropertyName("title")] string Title,
    [property: JsonPropertyName("created_at")] DateTimeOffset CreatedAt,
    [property: JsonPropertyName("updated_at")] DateTimeOffset UpdatedAt,
    [property: JsonPropertyName("archived")] bool Archived,
    [property: JsonPropertyName("messages")] List<ConversationMessage> Messages,
    [property: JsonPropertyName("work_items")] List<ConversationWorkItem> WorkItems
);

public record ConversationCreateRequest(
    [property: JsonPropertyName("title")] string? Title = null
);

public record ConversationMessageRequest(
    [property: JsonPropertyName("content")] string Content,
    [property: JsonPropertyName("mode")] string Mode,
    [property: JsonPropertyName("model_override")] string? ModelOverride = null
)
{
    public ConversationMessageRequest(string content, ChatMode mode = ChatMode.Auto, string? modelOverride = null)
        : this(content, ToWireMode(mode), modelOverride)
    {
    }

    public static string ToWireMode(ChatMode mode) => mode switch
    {
        ChatMode.AnswerOnly => "answer_only",
        ChatMode.Task => "task",
        ChatMode.Research => "research",
        ChatMode.DesktopVision => "desktop_vision",
        ChatMode.Schedule => "schedule",
        _ => "auto"
    };
}

public record ConversationResponse(
    [property: JsonPropertyName("conversation")] Conversation Conversation
);

public record ConversationListResponse(
    [property: JsonPropertyName("conversations")] List<Conversation> Conversations,
    [property: JsonPropertyName("count")] int Count
);

public record ConversationMessageResponse(
    [property: JsonPropertyName("message")] ConversationMessage Message,
    [property: JsonPropertyName("work_item")] ConversationWorkItem? WorkItem = null,
    [property: JsonPropertyName("conversation_title")] string? ConversationTitle = null
);

public record WorkItemActionRequest(
    [property: JsonPropertyName("approved")] bool Approved = true,
    [property: JsonPropertyName("payload")] Dictionary<string, object>? Payload = null
);

public record WorkItemActionResponse(
    [property: JsonPropertyName("work_item")] ConversationWorkItem WorkItem,
    [property: JsonPropertyName("message")] ConversationMessage? Message = null
);
