using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;
using Nexora.Desktop.Models;

namespace Nexora.Desktop.Services;

public interface INexoraApiClient
{
    Task<HealthResponse> GetHealthAsync(CancellationToken cancellationToken = default);
    Task<LocalModelStatusResponse> GetModelsStatusAsync(CancellationToken cancellationToken = default);
    Task<ModelListResponseDto> ListLocalModelsAsync(CancellationToken cancellationToken = default);
    Task<string> GetActiveModelAsync(CancellationToken cancellationToken = default);
    Task<bool> SetActiveModelAsync(string modelName, CancellationToken cancellationToken = default);
    Task<AirLLMRegisterResponseDto> RegisterAirLlmModelAsync(string repoId, string compression = "none", int maxSeqLen = 2048, CancellationToken cancellationToken = default);
    Task<bool> DeleteLocalModelAsync(string modelName, CancellationToken cancellationToken = default);
    Task<SetModelsDirectoryResponse> SetModelsDirectoryAsync(string modelsDir, CancellationToken cancellationToken = default);
    Task<HuggingFaceRepoFilesResponseDto> ListHuggingFaceFilesAsync(string repoId, string revision = "main", CancellationToken cancellationToken = default);
    Task<ModelDownloadJobDto> StartModelDownloadAsync(string repoId, string filename, string revision = "main", CancellationToken cancellationToken = default);
    Task<IReadOnlyList<ModelDownloadJobDto>> ListModelDownloadsAsync(CancellationToken cancellationToken = default);
    Task<ModelDownloadJobDto> CancelModelDownloadAsync(string jobId, CancellationToken cancellationToken = default);
    Task<ModelProfileListResponse> GetModelProfilesAsync(bool refresh = false, CancellationToken cancellationToken = default);
    Task<AgentTask> CreateTaskAsync(string prompt, string? profileId = null, string? executionMode = "auto", CancellationToken cancellationToken = default);
    Task<AgentTask> GetTaskAsync(string taskId, CancellationToken cancellationToken = default);
    Task<IReadOnlyList<AgentTask>> ListTasksAsync(CancellationToken cancellationToken = default);
    Task<AgentTask> CancelTaskAsync(string taskId, CancellationToken cancellationToken = default);
    Task<AgentTask> DecideApprovalAsync(string taskId, string approvalId, bool approved, CancellationToken cancellationToken = default);

    // Phase 7: Skills and GitHub Discovery
    Task<IReadOnlyList<SkillSummaryDto>> ListSkillsAsync(bool enabledOnly = false, string? role = null, CancellationToken cancellationToken = default);
    Task<SkillBundleDto> GetSkillAsync(string skillId, string? version = null, CancellationToken cancellationToken = default);
    Task<SkillBundleDto> PatchSkillAsync(string skillId, bool? isEnabled = null, string? activeVersion = null, CancellationToken cancellationToken = default);
    Task<bool> DeleteSkillAsync(string skillId, string? version = null, CancellationToken cancellationToken = default);
    Task<IReadOnlyList<SkillDiscoveryCandidateDto>> SearchDiscoveryAsync(string query, int page = 1, int perPage = 10, CancellationToken cancellationToken = default);
    Task<SkillDiscoveryCandidateDto> PreviewDiscoveryAsync(string owner, string repo, string branch = "main", string? path = null, CancellationToken cancellationToken = default);
    Task<SkillBundleDto> InstallSkillAsync(InstallSkillRequestDto request, CancellationToken cancellationToken = default);
    Task<SkillBundleDto> ImportSkillFolderAsync(SkillImportFolderRequestDto request, CancellationToken cancellationToken = default);
    Task<SkillBundleDto> ImportSkillPasteAsync(SkillImportPasteRequestDto request, CancellationToken cancellationToken = default);
    Task<SkillReadmePreviewResponseDto> PreviewSkillReadmeAsync(string owner, string repo, string branch = "main", CancellationToken cancellationToken = default);
    Task<GitHubRateLimitStatusDto> GetGitHubRateLimitAsync(CancellationToken cancellationToken = default);

    // Phase 8: Universal MCP Platform
    Task<IReadOnlyList<McpServerRecordDto>> ListMcpServersAsync(CancellationToken cancellationToken = default);
    Task<McpServerRecordDto> GetMcpServerAsync(string serverId, CancellationToken cancellationToken = default);
    Task<McpServerRecordDto> RegisterMcpServerAsync(McpServerCreateRequestDto request, CancellationToken cancellationToken = default);
    Task<McpServerRecordDto> UpdateMcpServerAsync(string serverId, McpServerUpdateRequestDto request, CancellationToken cancellationToken = default);
    Task<bool> DeleteMcpServerAsync(string serverId, CancellationToken cancellationToken = default);
    Task<McpServerRecordDto> ApproveMcpServerAsync(string serverId, CancellationToken cancellationToken = default);
    Task<McpInspectionReportDto> InspectMcpManifestAsync(McpServerCreateRequestDto request, CancellationToken cancellationToken = default);
    Task<McpTestConnectionResultDto> TestMcpConnectionAsync(McpServerCreateRequestDto request, CancellationToken cancellationToken = default);
    Task<McpServerRecordDto> ApproveMcpManifestAsync(McpOnboardApproveRequestDto request, CancellationToken cancellationToken = default);
    Task<McpServerRecordDto> ConnectMcpServerAsync(string serverId, CancellationToken cancellationToken = default);
    Task<McpServerRecordDto> DisconnectMcpServerAsync(string serverId, CancellationToken cancellationToken = default);
    Task<McpPingResponseDto> PingMcpServerAsync(string serverId, CancellationToken cancellationToken = default);
    Task<IReadOnlyList<McpVaultItemSummaryDto>> ListMcpVaultSecretsAsync(CancellationToken cancellationToken = default);
    Task<McpVaultItemSummaryDto> WriteMcpVaultSecretAsync(McpVaultWriteRequestDto request, CancellationToken cancellationToken = default);
    Task<bool> DeleteMcpVaultSecretAsync(string key, CancellationToken cancellationToken = default);

    // Phase 9: Browser and Internet Research
    Task<IReadOnlyList<SearchResultDto>> SearchWebAsync(string query, int maxResults = 5, CancellationToken cancellationToken = default);
    Task<FetchResultDto> FetchWebpageAsync(string url, bool renderJs = false, bool takeScreenshot = false, CancellationToken cancellationToken = default);
    Task<IReadOnlyList<ResearchEvidenceDto>> ListTaskEvidenceAsync(string taskId, CancellationToken cancellationToken = default);
    Task<ResearchEvidenceDto> GetEvidenceDetailAsync(string taskId, string evidenceId, CancellationToken cancellationToken = default);
    Task<IReadOnlyList<QuarantineItemDto>> ListQuarantinedDownloadsAsync(string taskId, CancellationToken cancellationToken = default);
    Task<bool> DeleteQuarantinedDownloadAsync(string taskId, string filename, CancellationToken cancellationToken = default);

    // Phase 10: Generated Tools and Sandbox Platform
    Task<ToolValidationReportDto> ValidateToolProposalAsync(GeneratedToolProposalDto proposal, CancellationToken cancellationToken = default);
    Task<SandboxRunResultDto> RunSandboxTrialAsync(TrialRunRequestDto request, CancellationToken cancellationToken = default);
    Task<IReadOnlyList<SandboxRunResultDto>> ListSandboxEvidenceAsync(int limit = 50, CancellationToken cancellationToken = default);
    Task<SandboxRunResultDto> GetSandboxEvidenceAsync(string runId, CancellationToken cancellationToken = default);
    Task<IReadOnlyList<GeneratedToolRecordDto>> ListGeneratedToolsAsync(CancellationToken cancellationToken = default);
    Task<GeneratedToolRecordDto> GetGeneratedToolAsync(string toolName, string? version = null, CancellationToken cancellationToken = default);
    Task<IReadOnlyList<string>> ListGeneratedToolVersionsAsync(string toolName, CancellationToken cancellationToken = default);
    Task<GeneratedToolRecordDto> PromoteToolAsync(ToolPromotionRequestDto request, CancellationToken cancellationToken = default);
    Task<GeneratedToolRecordDto> UpdateGeneratedToolAsync(string toolName, ToolUpdateRequestDto request, CancellationToken cancellationToken = default);
    Task<bool> DeleteGeneratedToolAsync(string toolName, CancellationToken cancellationToken = default);

    // Phase 11: Memory and Persistence Platform
    Task<IReadOnlyList<MemoryRecordDto>> ListMemoriesAsync(string? category = null, string? status = null, string? query = null, int limit = 50, CancellationToken cancellationToken = default);
    Task<MemoryRecordDto> CreateMemoryAsync(MemoryProposalDto proposal, bool autoApprove = false, CancellationToken cancellationToken = default);
    Task<MemoryRecordDto> GetMemoryAsync(string memoryId, CancellationToken cancellationToken = default);
    Task<MemoryRecordDto> UpdateMemoryAsync(string memoryId, MemoryUpdateRequestDto request, CancellationToken cancellationToken = default);
    Task<MemoryRecordDto> ApproveMemoryAsync(string memoryId, CancellationToken cancellationToken = default);
    Task<bool> RevokeMemoryAsync(string memoryId, string reason = "Revoked by operator", CancellationToken cancellationToken = default);
    Task<bool> DeleteMemoryAsync(string memoryId, CancellationToken cancellationToken = default);
    Task<IReadOnlyList<MemoryAuditEntryDto>> ListMemoryAuditAsync(string? memoryId = null, int limit = 50, CancellationToken cancellationToken = default);
    Task<MemoryBackupInfoDto> CreateMemoryBackupAsync(CancellationToken cancellationToken = default);
    Task<IReadOnlyList<MemoryBackupInfoDto>> ListMemoryBackupsAsync(CancellationToken cancellationToken = default);
    Task<bool> RestoreMemoryBackupAsync(string backupPath, CancellationToken cancellationToken = default);
    Task<string> ExportMemoriesAsync(string format = "json", CancellationToken cancellationToken = default);

    // Phase 12: Desktop Vision and Interaction Platform
    Task<IReadOnlyList<WindowSummaryDto>> ListDesktopWindowsAsync(string? query = null, bool includeShielded = false, CancellationToken cancellationToken = default);
    Task<TargetWindowBindingDto> BindDesktopWindowAsync(int hwnd, CancellationToken cancellationToken = default);
    Task<TargetWindowBindingDto?> GetActiveDesktopBindingAsync(CancellationToken cancellationToken = default);
    Task<bool> ReleaseDesktopBindingAsync(CancellationToken cancellationToken = default);
    Task<UIElementNodeDto> InspectDesktopTreeAsync(int? hwnd = null, int maxDepth = 4, CancellationToken cancellationToken = default);
    Task<ScreenshotEvidenceDto> CaptureDesktopWindowAsync(int? hwnd = null, string taskId = "default_task", CancellationToken cancellationToken = default);
    Task<DesktopActionResultDto> ExecuteDesktopActionAsync(DesktopActionRequestDto request, string taskId = "default_task", CancellationToken cancellationToken = default);
    Task<bool> TriggerEmergencyStopAsync(string reason = "Operator emergency stop", CancellationToken cancellationToken = default);
    Task<bool> ResetEmergencyStopAsync(CancellationToken cancellationToken = default);
    Task<IReadOnlyList<ScreenshotEvidenceDto>> ListDesktopEvidenceAsync(string? taskId = null, CancellationToken cancellationToken = default);

    // Phase 15: Autonomous Desktop Loop
    Task<AutonomousSessionStateDto> StartAutonomousSessionAsync(AutonomousSessionConfigDto config, CancellationToken cancellationToken = default);
    Task<AutonomousStepResultDto> ExecuteAutonomousStepAsync(string sessionId, DesktopActionRequestDto? action = null, CancellationToken cancellationToken = default);
    Task<AutonomousSessionStateDto> PauseAutonomousSessionAsync(string sessionId, CancellationToken cancellationToken = default);
    Task<AutonomousSessionStateDto> ResumeAutonomousSessionAsync(string sessionId, CancellationToken cancellationToken = default);
    Task<AutonomousSessionStateDto> StopAutonomousSessionAsync(string sessionId, string reason = "Stopped by operator", CancellationToken cancellationToken = default);
    Task<AutonomousSessionStateDto> GetAutonomousSessionAsync(string sessionId, CancellationToken cancellationToken = default);

    // Phase 13: Scheduler and Background Work
    Task<IReadOnlyList<ScheduleDto>> ListSchedulesAsync(string? status = null, CancellationToken cancellationToken = default);
    Task<ScheduleDto> CreateScheduleAsync(ScheduleCreateRequest request, CancellationToken cancellationToken = default);
    Task<ScheduleDto> GetScheduleAsync(string scheduleId, CancellationToken cancellationToken = default);
    Task<ScheduleDto> UpdateScheduleAsync(string scheduleId, ScheduleUpdateRequest request, CancellationToken cancellationToken = default);
    Task<ScheduleDto> PauseScheduleAsync(string scheduleId, CancellationToken cancellationToken = default);
    Task<ScheduleDto> ResumeScheduleAsync(string scheduleId, CancellationToken cancellationToken = default);
    Task<bool> DeleteScheduleAsync(string scheduleId, CancellationToken cancellationToken = default);
    Task<ScheduleRunDto> TriggerScheduleAsync(string scheduleId, CancellationToken cancellationToken = default);
    Task<IReadOnlyList<ScheduleRunDto>> ListScheduleRunsAsync(string? scheduleId = null, string? status = null, int limit = 50, CancellationToken cancellationToken = default);

    // Phase 15: Chat-First Experience and Conversations
    Task<IReadOnlyList<Conversation>> ListConversationsAsync(CancellationToken cancellationToken = default);
    Task<Conversation> CreateConversationAsync(string? title = null, CancellationToken cancellationToken = default);
    Task<Conversation> GetConversationAsync(string conversationId, CancellationToken cancellationToken = default);
    Task<bool> DeleteConversationAsync(string conversationId, CancellationToken cancellationToken = default);
    Task<ConversationMessageResponse> SendChatMessageAsync(string conversationId, string content, ChatMode mode = ChatMode.Auto, string? modelOverride = null, CancellationToken cancellationToken = default);

    Task<ConversationMessageResponse> StreamChatMessageAsync(
        string conversationId,
        string content,
        Action<string> onToken,
        ChatMode mode = ChatMode.Auto,
        string? modelOverride = null,
        CancellationToken cancellationToken = default)
        => SendChatMessageAsync(conversationId, content, mode, modelOverride, cancellationToken);

    Task<bool> CancelChatGenerationAsync(string conversationId, CancellationToken cancellationToken = default)
        => Task.FromResult(false);

    Task<WorkItemActionResponse> ConfirmWorkItemAsync(
        string conversationId,
        string workItemId,
        bool approved = true,
        Dictionary<string, object>? payload = null,
        CancellationToken cancellationToken = default)
        => throw new NotImplementedException();

    Task<LogsResponseDto> GetLogsAsync(int limit = 200, CancellationToken cancellationToken = default)
        => Task.FromResult(new LogsResponseDto(string.Empty, 0, new List<string>()));

    Task<IReadOnlyList<CentralToolItemDto>> GetRegisteredToolsAsync(string? source = null, string? category = null, CancellationToken cancellationToken = default)
        => Task.FromResult<IReadOnlyList<CentralToolItemDto>>(Array.Empty<CentralToolItemDto>());

    Task<CentralToolItemDto?> PatchRegisteredToolAsync(string toolName, CentralToolPatchRequestDto request, CancellationToken cancellationToken = default)
        => Task.FromResult<CentralToolItemDto?>(null);

    Task<IReadOnlyList<ToolExecutionEntryDto>> GetToolExecutionHistoryAsync(string? toolName = null, string? source = null, int limit = 100, CancellationToken cancellationToken = default)
        => Task.FromResult<IReadOnlyList<ToolExecutionEntryDto>>(Array.Empty<ToolExecutionEntryDto>());

    // Hybrid RAG & Multi-Tier Cache
    Task<RagStatusDto> GetRagStatusAsync(CancellationToken cancellationToken = default)
        => Task.FromResult(new RagStatusDto());

    Task<RagModelConfigDto> GetRagModelAsync(CancellationToken cancellationToken = default)
        => Task.FromResult(new RagModelConfigDto());

    Task<RagModelConfigDto> SetRagModelAsync(string model, bool reembedExisting = true, CancellationToken cancellationToken = default)
        => Task.FromResult(new RagModelConfigDto { Model = model });

    Task<IReadOnlyList<RagDocumentDto>> ListRagDocumentsAsync(string? sourceType = null, string? query = null, int limit = 100, CancellationToken cancellationToken = default)
        => Task.FromResult<IReadOnlyList<RagDocumentDto>>(Array.Empty<RagDocumentDto>());

    Task<RagIngestResultDto> IngestRagFileAsync(string path, bool force = false, CancellationToken cancellationToken = default)
        => Task.FromResult(new RagIngestResultDto());

    Task<RagDirectoryIngestResultDto> IngestRagDirectoryAsync(string path, string fileGlob = "*", bool recursive = true, bool force = false, CancellationToken cancellationToken = default)
        => Task.FromResult(new RagDirectoryIngestResultDto());

    Task<RagQueryResponseDto> QueryRagAsync(string query, int topK = 6, string[]? sourceTypes = null, CancellationToken cancellationToken = default)
        => Task.FromResult(new RagQueryResponseDto { Query = query });

    Task<bool> DeleteRagDocumentAsync(string docId, CancellationToken cancellationToken = default)
        => Task.FromResult(false);

    Task<bool> ReindexConversationsRagAsync(CancellationToken cancellationToken = default)
        => Task.FromResult(false);

    Task<CacheStatsDto> GetCacheStatsAsync(CancellationToken cancellationToken = default)
        => Task.FromResult(new CacheStatsDto());

    Task<CacheActionResponseDto> ClearCacheAsync(string? @namespace = null, CancellationToken cancellationToken = default)
        => Task.FromResult(new CacheActionResponseDto());

    Task<CacheActionResponseDto> PruneCacheAsync(CancellationToken cancellationToken = default)
        => Task.FromResult(new CacheActionResponseDto());
}
