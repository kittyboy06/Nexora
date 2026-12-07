using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;
using Nexora.Desktop.Models;

namespace Nexora.Desktop.Services;

public interface IHealthAndModelsApi
{
    Task<HealthResponse> GetHealthAsync(CancellationToken cancellationToken = default);
    Task<LogsResponseDto> GetLogsAsync(int limit = 200, CancellationToken cancellationToken = default)
        => Task.FromResult(new LogsResponseDto(string.Empty, 0, new List<string>()));
    Task<LocalModelStatusResponse> GetModelsStatusAsync(CancellationToken cancellationToken = default);
    Task<ModelListResponseDto> ListLocalModelsAsync(CancellationToken cancellationToken = default);
    Task<bool> SetActiveModelAsync(string modelName, CancellationToken cancellationToken = default);
    Task<AirLLMRegisterResponseDto> RegisterAirLlmModelAsync(string repoId, string compression = "none", int maxSeqLen = 2048, CancellationToken cancellationToken = default);
    Task<bool> DeleteLocalModelAsync(string modelName, CancellationToken cancellationToken = default);
    Task<SetModelsDirectoryResponse> SetModelsDirectoryAsync(string modelsDir, CancellationToken cancellationToken = default);
    Task<HuggingFaceRepoFilesResponseDto> ListHuggingFaceFilesAsync(string repoId, string revision = "main", CancellationToken cancellationToken = default);
    Task<ModelDownloadJobDto> StartModelDownloadAsync(string repoId, string filename, string revision = "main", CancellationToken cancellationToken = default);
    Task<IReadOnlyList<ModelDownloadJobDto>> ListModelDownloadsAsync(CancellationToken cancellationToken = default);
    Task<ModelDownloadJobDto> CancelModelDownloadAsync(string jobId, CancellationToken cancellationToken = default);
    Task<ModelProfileListResponse> GetModelProfilesAsync(bool refresh = false, CancellationToken cancellationToken = default);
}

public interface ITaskApi
{
    Task<AgentTask> CreateTaskAsync(string prompt, string? profileId = null, string? executionMode = "auto", CancellationToken cancellationToken = default);
    Task<AgentTask> GetTaskAsync(string taskId, CancellationToken cancellationToken = default);
    Task<IReadOnlyList<AgentTask>> ListTasksAsync(CancellationToken cancellationToken = default);
    Task<AgentTask> CancelTaskAsync(string taskId, CancellationToken cancellationToken = default);
    Task<AgentTask> DecideApprovalAsync(string taskId, string approvalId, bool approved, CancellationToken cancellationToken = default);
}

public interface IConversationApi
{
    Task<IReadOnlyList<Conversation>> ListConversationsAsync(CancellationToken cancellationToken = default);
    Task<Conversation> CreateConversationAsync(string? title = null, CancellationToken cancellationToken = default);
    Task<Conversation> GetConversationAsync(string conversationId, CancellationToken cancellationToken = default);
    Task<bool> DeleteConversationAsync(string conversationId, CancellationToken cancellationToken = default);
    Task<ConversationMessageResponse> StreamChatMessageAsync(
        string conversationId,
        string content,
        Action<string> onToken,
        ChatMode mode = ChatMode.Auto,
        string? modelOverride = null,
        CancellationToken cancellationToken = default);
    Task<bool> CancelChatGenerationAsync(string conversationId, CancellationToken cancellationToken = default)
        => Task.FromResult(false);
    Task<WorkItemActionResponse> ConfirmWorkItemAsync(
        string conversationId,
        string workItemId,
        bool approved = true,
        Dictionary<string, object>? payload = null,
        CancellationToken cancellationToken = default)
        => throw new NotImplementedException();
}

public interface ISkillApi
{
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
}

public interface IMcpApi
{
    Task<IReadOnlyList<McpServerRecordDto>> ListMcpServersAsync(CancellationToken cancellationToken = default);
    Task<McpServerRecordDto> RegisterMcpServerAsync(McpServerCreateRequestDto request, CancellationToken cancellationToken = default);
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
}

public interface IToolsAndSandboxApi
{
    Task<IReadOnlyList<CentralToolItemDto>> GetRegisteredToolsAsync(string? source = null, string? category = null, CancellationToken cancellationToken = default)
        => Task.FromResult<IReadOnlyList<CentralToolItemDto>>(Array.Empty<CentralToolItemDto>());
    Task<CentralToolItemDto?> PatchRegisteredToolAsync(string toolName, CentralToolPatchRequestDto request, CancellationToken cancellationToken = default)
        => Task.FromResult<CentralToolItemDto?>(null);
    Task<IReadOnlyList<ToolExecutionEntryDto>> GetToolExecutionHistoryAsync(string? toolName = null, string? source = null, int limit = 100, CancellationToken cancellationToken = default)
        => Task.FromResult<IReadOnlyList<ToolExecutionEntryDto>>(Array.Empty<ToolExecutionEntryDto>());
    Task<ToolValidationReportDto> ValidateToolProposalAsync(GeneratedToolProposalDto proposal, CancellationToken cancellationToken = default);
    Task<SandboxRunResultDto> RunSandboxTrialAsync(TrialRunRequestDto request, CancellationToken cancellationToken = default);
    Task<IReadOnlyList<SandboxRunResultDto>> ListSandboxEvidenceAsync(int limit = 50, CancellationToken cancellationToken = default);
    Task<IReadOnlyList<GeneratedToolRecordDto>> ListGeneratedToolsAsync(CancellationToken cancellationToken = default);
    Task<IReadOnlyList<string>> ListGeneratedToolVersionsAsync(string toolName, CancellationToken cancellationToken = default);
    Task<GeneratedToolRecordDto> PromoteToolAsync(ToolPromotionRequestDto request, CancellationToken cancellationToken = default);
    Task<GeneratedToolRecordDto> UpdateGeneratedToolAsync(string toolName, ToolUpdateRequestDto request, CancellationToken cancellationToken = default);
    Task<bool> DeleteGeneratedToolAsync(string toolName, CancellationToken cancellationToken = default);
}

public interface IRagAndCacheApi
{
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

public interface IResearchApi
{
    Task<IReadOnlyList<SearchResultDto>> SearchWebAsync(string query, int maxResults = 5, CancellationToken cancellationToken = default);
    Task<IReadOnlyList<ResearchEvidenceDto>> ListTaskEvidenceAsync(string taskId, CancellationToken cancellationToken = default);
    Task<IReadOnlyList<QuarantineItemDto>> ListQuarantinedDownloadsAsync(string taskId, CancellationToken cancellationToken = default);
}

public interface IDesktopEmergencyApi
{
    Task<bool> TriggerEmergencyStopAsync(string reason = "Operator emergency stop", CancellationToken cancellationToken = default);
}

public interface INexoraApiClient :
    IHealthAndModelsApi,
    ITaskApi,
    IConversationApi,
    ISkillApi,
    IMcpApi,
    IToolsAndSandboxApi,
    IRagAndCacheApi,
    IResearchApi,
    IDesktopEmergencyApi
{
}
