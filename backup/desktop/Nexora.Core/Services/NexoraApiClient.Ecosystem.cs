using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;
using Nexora.Desktop.Models;

namespace Nexora.Desktop.Services;

public partial class NexoraApiClient
{
    // Skills & GitHub Discovery

    public async Task<IReadOnlyList<SkillSummaryDto>> ListSkillsAsync(
        bool enabledOnly = false,
        string? role = null,
        CancellationToken cancellationToken = default)
    {
        var url = $"/api/skills?enabled_only={enabledOnly.ToString().ToLowerInvariant()}";
        if (!string.IsNullOrEmpty(role))
        {
            url += $"&role={Uri.EscapeDataString(role)}";
        }
        return await ApiHttpHelper.GetListAsync<SkillSummaryDto>(_httpClient, url, cancellationToken);
    }

    public Task<SkillBundleDto> GetSkillAsync(
        string skillId,
        string? version = null,
        CancellationToken cancellationToken = default)
    {
        var url = $"/api/skills/{Uri.EscapeDataString(skillId)}";
        if (!string.IsNullOrEmpty(version))
        {
            url += $"?version={Uri.EscapeDataString(version)}";
        }
        return ApiHttpHelper.GetAsync<SkillBundleDto>(_httpClient, url, cancellationToken);
    }

    public Task<SkillBundleDto> PatchSkillAsync(
        string skillId,
        bool? isEnabled = null,
        string? activeVersion = null,
        CancellationToken cancellationToken = default)
    {
        var payload = new Dictionary<string, object?>();
        if (isEnabled.HasValue) payload["is_enabled"] = isEnabled.Value;
        if (!string.IsNullOrEmpty(activeVersion)) payload["active_version"] = activeVersion;
        return ApiHttpHelper.PatchJsonAsync<Dictionary<string, object?>, SkillBundleDto>(
            _httpClient,
            $"/api/skills/{Uri.EscapeDataString(skillId)}",
            payload,
            cancellationToken);
    }

    public Task<bool> DeleteSkillAsync(
        string skillId,
        string? version = null,
        CancellationToken cancellationToken = default)
    {
        var url = $"/api/skills/{Uri.EscapeDataString(skillId)}";
        if (!string.IsNullOrEmpty(version))
        {
            url += $"?version={Uri.EscapeDataString(version)}";
        }
        return ApiHttpHelper.DeleteSuccessAsync(_httpClient, url, cancellationToken);
    }

    public async Task<IReadOnlyList<SkillDiscoveryCandidateDto>> SearchDiscoveryAsync(
        string query,
        int page = 1,
        int perPage = 10,
        CancellationToken cancellationToken = default)
        => await ApiHttpHelper.GetListAsync<SkillDiscoveryCandidateDto>(
            _httpClient,
            $"/api/skills/discover/search?q={Uri.EscapeDataString(query)}&page={page}&per_page={perPage}",
            cancellationToken);

    public Task<SkillDiscoveryCandidateDto> PreviewDiscoveryAsync(
        string owner,
        string repo,
        string branch = "main",
        string? path = null,
        CancellationToken cancellationToken = default)
    {
        var url = $"/api/skills/discover/preview?owner={Uri.EscapeDataString(owner)}&repo={Uri.EscapeDataString(repo)}&branch={Uri.EscapeDataString(branch)}";
        if (!string.IsNullOrEmpty(path))
        {
            url += $"&path={Uri.EscapeDataString(path)}";
        }
        return ApiHttpHelper.GetAsync<SkillDiscoveryCandidateDto>(_httpClient, url, cancellationToken);
    }

    public Task<SkillBundleDto> InstallSkillAsync(InstallSkillRequestDto request, CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostJsonAsync<InstallSkillRequestDto, SkillBundleDto>(_httpClient, "/api/skills/install", request, cancellationToken);

    public Task<SkillBundleDto> ImportSkillFolderAsync(SkillImportFolderRequestDto request, CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostJsonAsync<SkillImportFolderRequestDto, SkillBundleDto>(_httpClient, "/api/skills/import/folder", request, cancellationToken);

    public Task<SkillBundleDto> ImportSkillPasteAsync(SkillImportPasteRequestDto request, CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostJsonAsync<SkillImportPasteRequestDto, SkillBundleDto>(_httpClient, "/api/skills/import/paste", request, cancellationToken);

    public Task<SkillReadmePreviewResponseDto> PreviewSkillReadmeAsync(
        string owner,
        string repo,
        string branch = "main",
        CancellationToken cancellationToken = default)
        => ApiHttpHelper.GetAsync<SkillReadmePreviewResponseDto>(
            _httpClient,
            $"/api/skills/preview/readme?owner={Uri.EscapeDataString(owner)}&repo={Uri.EscapeDataString(repo)}&branch={Uri.EscapeDataString(branch)}",
            cancellationToken);

    public Task<GitHubRateLimitStatusDto> GetGitHubRateLimitAsync(CancellationToken cancellationToken = default)
        => ApiHttpHelper.GetAsync<GitHubRateLimitStatusDto>(_httpClient, "/api/skills/discover/rate-limit", cancellationToken);

    // Universal MCP Platform

    public async Task<IReadOnlyList<McpServerRecordDto>> ListMcpServersAsync(CancellationToken cancellationToken = default)
        => await ApiHttpHelper.GetListAsync<McpServerRecordDto>(_httpClient, "/api/mcp/servers", cancellationToken);

    public Task<McpServerRecordDto> RegisterMcpServerAsync(McpServerCreateRequestDto request, CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostJsonAsync<McpServerCreateRequestDto, McpServerRecordDto>(_httpClient, "/api/mcp/servers", request, cancellationToken);

    public Task<bool> DeleteMcpServerAsync(string serverId, CancellationToken cancellationToken = default)
        => ApiHttpHelper.TryDeleteAsync(_httpClient, $"/api/mcp/servers/{Uri.EscapeDataString(serverId)}", cancellationToken);

    public Task<McpServerRecordDto> ApproveMcpServerAsync(string serverId, CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostEmptyAsync<McpServerRecordDto>(_httpClient, $"/api/mcp/servers/{Uri.EscapeDataString(serverId)}/approve", cancellationToken);

    public Task<McpInspectionReportDto> InspectMcpManifestAsync(McpServerCreateRequestDto request, CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostJsonAsync<McpServerCreateRequestDto, McpInspectionReportDto>(_httpClient, "/api/mcp/onboard/inspect", request, cancellationToken);

    public Task<McpTestConnectionResultDto> TestMcpConnectionAsync(McpServerCreateRequestDto request, CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostJsonAsync<McpServerCreateRequestDto, McpTestConnectionResultDto>(_httpClient, "/api/mcp/onboard/test", request, cancellationToken);

    public Task<McpServerRecordDto> ApproveMcpManifestAsync(McpOnboardApproveRequestDto request, CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostJsonAsync<McpOnboardApproveRequestDto, McpServerRecordDto>(_httpClient, "/api/mcp/onboard/approve", request, cancellationToken);

    public Task<McpServerRecordDto> ConnectMcpServerAsync(string serverId, CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostEmptyAsync<McpServerRecordDto>(_httpClient, $"/api/mcp/servers/{Uri.EscapeDataString(serverId)}/connect", cancellationToken);

    public Task<McpServerRecordDto> DisconnectMcpServerAsync(string serverId, CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostEmptyAsync<McpServerRecordDto>(_httpClient, $"/api/mcp/servers/{Uri.EscapeDataString(serverId)}/disconnect", cancellationToken);

    public Task<McpPingResponseDto> PingMcpServerAsync(string serverId, CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostEmptyAsync<McpPingResponseDto>(_httpClient, $"/api/mcp/servers/{Uri.EscapeDataString(serverId)}/ping", cancellationToken);

    public async Task<IReadOnlyList<McpVaultItemSummaryDto>> ListMcpVaultSecretsAsync(CancellationToken cancellationToken = default)
        => await ApiHttpHelper.GetListAsync<McpVaultItemSummaryDto>(_httpClient, "/api/mcp/vault", cancellationToken);

    public Task<McpVaultItemSummaryDto> WriteMcpVaultSecretAsync(McpVaultWriteRequestDto request, CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostJsonAsync<McpVaultWriteRequestDto, McpVaultItemSummaryDto>(_httpClient, "/api/mcp/vault", request, cancellationToken);

    public Task<bool> DeleteMcpVaultSecretAsync(string key, CancellationToken cancellationToken = default)
        => ApiHttpHelper.TryDeleteAsync(_httpClient, $"/api/mcp/vault/{Uri.EscapeDataString(key)}", cancellationToken);

    // Research Evidence & Quarantine

    public async Task<IReadOnlyList<SearchResultDto>> SearchWebAsync(
        string query,
        int maxResults = 5,
        CancellationToken cancellationToken = default)
        => await ApiHttpHelper.PostJsonAsync<ResearchSearchRequestDto, List<SearchResultDto>>(
            _httpClient,
            "/api/research/search",
            new ResearchSearchRequestDto { Query = query, MaxResults = maxResults },
            cancellationToken);

    public async Task<IReadOnlyList<ResearchEvidenceDto>> ListTaskEvidenceAsync(string taskId, CancellationToken cancellationToken = default)
        => await ApiHttpHelper.GetListAsync<ResearchEvidenceDto>(_httpClient, $"/api/research/evidence/{Uri.EscapeDataString(taskId)}", cancellationToken);

    public async Task<IReadOnlyList<QuarantineItemDto>> ListQuarantinedDownloadsAsync(string taskId, CancellationToken cancellationToken = default)
        => await ApiHttpHelper.GetListAsync<QuarantineItemDto>(_httpClient, $"/api/research/quarantine/{Uri.EscapeDataString(taskId)}", cancellationToken);

    // Central Tools Registry & Sandbox Platform

    public async Task<IReadOnlyList<CentralToolItemDto>> GetRegisteredToolsAsync(
        string? source = null,
        string? category = null,
        CancellationToken cancellationToken = default)
    {
        var qs = new List<string>();
        if (!string.IsNullOrWhiteSpace(source)) qs.Add($"source={Uri.EscapeDataString(source)}");
        if (!string.IsNullOrWhiteSpace(category)) qs.Add($"category={Uri.EscapeDataString(category)}");
        var url = qs.Count > 0 ? $"/api/tools?{string.Join("&", qs)}" : "/api/tools";
        var body = await ApiHttpHelper.GetOrDefaultAsync<ToolListResponseDto>(_httpClient, url, cancellationToken);
        return body?.Tools ?? new List<CentralToolItemDto>();
    }

    public async Task<CentralToolItemDto?> PatchRegisteredToolAsync(
        string toolName,
        CentralToolPatchRequestDto request,
        CancellationToken cancellationToken = default)
    {
        var body = await ApiHttpHelper.PatchJsonAsync<CentralToolPatchRequestDto, CentralToolPatchResponseDto?>(
            _httpClient,
            $"/api/tools/{Uri.EscapeDataString(toolName)}",
            request,
            cancellationToken);
        return body?.Tool;
    }

    public async Task<IReadOnlyList<ToolExecutionEntryDto>> GetToolExecutionHistoryAsync(
        string? toolName = null,
        string? source = null,
        int limit = 100,
        CancellationToken cancellationToken = default)
    {
        var qs = new List<string> { $"limit={limit}" };
        if (!string.IsNullOrWhiteSpace(toolName)) qs.Add($"tool_name={Uri.EscapeDataString(toolName)}");
        if (!string.IsNullOrWhiteSpace(source)) qs.Add($"source={Uri.EscapeDataString(source)}");
        var body = await ApiHttpHelper.GetOrDefaultAsync<ToolHistoryResponseDto>(
            _httpClient,
            $"/api/tools/history?{string.Join("&", qs)}",
            cancellationToken);
        return body?.Entries ?? new List<ToolExecutionEntryDto>();
    }

    public Task<ToolValidationReportDto> ValidateToolProposalAsync(GeneratedToolProposalDto proposal, CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostJsonAsync<GeneratedToolProposalDto, ToolValidationReportDto>(_httpClient, "/api/sandbox/validate", proposal, cancellationToken);

    public Task<SandboxRunResultDto> RunSandboxTrialAsync(TrialRunRequestDto request, CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostJsonAsync<TrialRunRequestDto, SandboxRunResultDto>(_httpClient, "/api/sandbox/trial", request, cancellationToken);

    public async Task<IReadOnlyList<SandboxRunResultDto>> ListSandboxEvidenceAsync(int limit = 50, CancellationToken cancellationToken = default)
        => await ApiHttpHelper.GetListAsync<SandboxRunResultDto>(_httpClient, $"/api/sandbox/evidence?limit={limit}", cancellationToken);

    public async Task<IReadOnlyList<GeneratedToolRecordDto>> ListGeneratedToolsAsync(CancellationToken cancellationToken = default)
        => await ApiHttpHelper.GetListAsync<GeneratedToolRecordDto>(_httpClient, "/api/sandbox/tools", cancellationToken);

    public async Task<IReadOnlyList<string>> ListGeneratedToolVersionsAsync(string toolName, CancellationToken cancellationToken = default)
        => await ApiHttpHelper.GetListAsync<string>(_httpClient, $"/api/sandbox/tools/{Uri.EscapeDataString(toolName)}/versions", cancellationToken);

    public Task<GeneratedToolRecordDto> PromoteToolAsync(ToolPromotionRequestDto request, CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostJsonAsync<ToolPromotionRequestDto, GeneratedToolRecordDto>(_httpClient, "/api/sandbox/tools/promote", request, cancellationToken);

    public Task<GeneratedToolRecordDto> UpdateGeneratedToolAsync(string toolName, ToolUpdateRequestDto request, CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostJsonAsync<ToolUpdateRequestDto, GeneratedToolRecordDto>(
            _httpClient,
            $"/api/sandbox/tools/{Uri.EscapeDataString(toolName)}/update",
            request,
            cancellationToken);

    public Task<bool> DeleteGeneratedToolAsync(string toolName, CancellationToken cancellationToken = default)
        => ApiHttpHelper.TryDeleteAsync(_httpClient, $"/api/sandbox/tools/{Uri.EscapeDataString(toolName)}", cancellationToken);

    // Hybrid RAG & Multi-Tier Cache

    public async Task<RagStatusDto> GetRagStatusAsync(CancellationToken cancellationToken = default)
        => await ApiHttpHelper.GetOrDefaultAsync<RagStatusDto>(_httpClient, "/api/rag/status", cancellationToken)
            ?? new RagStatusDto();

    public async Task<RagModelConfigDto> GetRagModelAsync(CancellationToken cancellationToken = default)
        => await ApiHttpHelper.GetOrDefaultAsync<RagModelConfigDto>(_httpClient, "/api/rag/model", cancellationToken)
            ?? new RagModelConfigDto();

    public async Task<RagModelConfigDto> SetRagModelAsync(
        string model,
        bool reembedExisting = true,
        CancellationToken cancellationToken = default)
        => await ApiHttpHelper.PostJsonOrDefaultAsync<object, RagModelConfigDto>(
            _httpClient,
            "/api/rag/model",
            new { model, reembed_existing = reembedExisting },
            cancellationToken) ?? new RagModelConfigDto { Model = model };

    public async Task<IReadOnlyList<RagDocumentDto>> ListRagDocumentsAsync(
        string? sourceType = null,
        string? query = null,
        int limit = 100,
        CancellationToken cancellationToken = default)
    {
        var url = $"/api/rag/documents?limit={limit}";
        if (!string.IsNullOrWhiteSpace(sourceType)) url += $"&source_type={Uri.EscapeDataString(sourceType)}";
        if (!string.IsNullOrWhiteSpace(query)) url += $"&query={Uri.EscapeDataString(query)}";
        return await ApiHttpHelper.GetListAsync<RagDocumentDto>(_httpClient, url, cancellationToken);
    }

    public async Task<RagIngestResultDto> IngestRagFileAsync(string path, bool force = false, CancellationToken cancellationToken = default)
        => await ApiHttpHelper.PostJsonOrDefaultAsync<object, RagIngestResultDto>(
            _httpClient,
            "/api/rag/ingest/file",
            new { path, force },
            cancellationToken) ?? new RagIngestResultDto();

    public async Task<RagDirectoryIngestResultDto> IngestRagDirectoryAsync(
        string path,
        string fileGlob = "*",
        bool recursive = true,
        bool force = false,
        CancellationToken cancellationToken = default)
        => await ApiHttpHelper.PostJsonOrDefaultAsync<object, RagDirectoryIngestResultDto>(
            _httpClient,
            "/api/rag/ingest/directory",
            new { path, file_glob = fileGlob, recursive, force },
            cancellationToken) ?? new RagDirectoryIngestResultDto();

    public async Task<RagQueryResponseDto> QueryRagAsync(
        string query,
        int topK = 6,
        string[]? sourceTypes = null,
        CancellationToken cancellationToken = default)
        => await ApiHttpHelper.PostJsonOrDefaultAsync<object, RagQueryResponseDto>(
            _httpClient,
            "/api/rag/query",
            new { query, top_k = topK, source_types = sourceTypes },
            cancellationToken) ?? new RagQueryResponseDto { Query = query };

    public Task<bool> DeleteRagDocumentAsync(string docId, CancellationToken cancellationToken = default)
        => ApiHttpHelper.TryDeleteAsync(_httpClient, $"/api/rag/documents/{Uri.EscapeDataString(docId)}", cancellationToken);

    public Task<bool> ReindexConversationsRagAsync(CancellationToken cancellationToken = default)
        => ApiHttpHelper.TryPostEmptyAsync(_httpClient, "/api/rag/reindex/conversations", cancellationToken);

    public async Task<CacheStatsDto> GetCacheStatsAsync(CancellationToken cancellationToken = default)
        => await ApiHttpHelper.GetOrDefaultAsync<CacheStatsDto>(_httpClient, "/api/cache/stats", cancellationToken)
            ?? new CacheStatsDto();

    public async Task<CacheActionResponseDto> ClearCacheAsync(string? @namespace = null, CancellationToken cancellationToken = default)
        => await ApiHttpHelper.PostJsonOrDefaultAsync<object, CacheActionResponseDto>(
            _httpClient,
            "/api/cache/clear",
            new { @namespace },
            cancellationToken) ?? new CacheActionResponseDto();

    public async Task<CacheActionResponseDto> PruneCacheAsync(CancellationToken cancellationToken = default)
        => await ApiHttpHelper.PostEmptyAsync<CacheActionResponseDto>(_httpClient, "/api/cache/prune", cancellationToken);
}
