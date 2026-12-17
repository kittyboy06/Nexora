using System;
using System.Collections.Generic;
using System.Text.Json;
using System.Text.Json.Serialization;
using CommunityToolkit.Mvvm.ComponentModel;

namespace Nexora.Desktop.Models;

/// <summary>
/// Serializes and deserializes snake_case wire enum values in System.Text.Json.
/// </summary>
public sealed class SnakeCaseEnumConverter<TEnum>()
    : JsonStringEnumConverter<TEnum>(JsonNamingPolicy.SnakeCaseLower)
    where TEnum : struct, Enum;

[JsonConverter(typeof(SnakeCaseEnumConverter<ChatMode>))]
public enum ChatMode
{
    Auto,
    AnswerOnly,
    Task,
    Research,
    DesktopVision,
    Schedule
}

[JsonConverter(typeof(SnakeCaseEnumConverter<WorkItemIntent>))]
public enum WorkItemIntent
{
    Answer,
    Task,
    Research,
    SkillImport,
    McpOnboard,
    DesktopVision,
    Schedule
}

[JsonConverter(typeof(SnakeCaseEnumConverter<WorkItemStatus>))]
public enum WorkItemStatus
{
    Draft,
    AwaitingConfirmation,
    Running,
    WaitingApproval,
    Completed,
    Failed,
    Cancelled
}

[JsonConverter(typeof(SnakeCaseEnumConverter<AuthorizationState>))]
public enum AuthorizationState
{
    None,
    ConfirmationNeeded,
    ApprovalPending,
    Approved,
    Rejected,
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
    private ThinkingParseResult? _cachedParsed;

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

    private ThinkingParseResult ExtractThinkingAndAnswer()
        => _cachedParsed ??= ThinkingBlockParser.Parse(RawContent, LinkedWorkItem);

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
        WorkItemIntent.Schedule or WorkItemIntent.DesktopVision => "Open Tasks",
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
    [property: JsonPropertyName("mode")] ChatMode Mode = ChatMode.Auto,
    [property: JsonPropertyName("model_override")] string? ModelOverride = null
);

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
