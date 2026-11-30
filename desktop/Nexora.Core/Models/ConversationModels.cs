using System;
using System.Collections.Generic;
using System.Text.Json.Serialization;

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

public record ChatTurnItem(
    ConversationMessage Message,
    ConversationWorkItem? LinkedWorkItem
)
{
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

    public string DisplayContent => CleanPlainText(RawContent);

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
