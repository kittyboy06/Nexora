using System;
using System.Collections.Generic;
using System.IO;
using System.Net.Http;
using System.Net.Http.Json;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Threading;
using System.Threading.Tasks;
using Nexora.Desktop.Models;

namespace Nexora.Desktop.Services;

public class NexoraApiClient : INexoraApiClient
{
    private readonly HttpClient _httpClient;
    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNameCaseInsensitive = true,
        Converters = { new JsonStringEnumConverter(JsonNamingPolicy.SnakeCaseLower) }
    };

    public NexoraApiClient(HttpClient httpClient)
    {
        _httpClient = httpClient ?? throw new ArgumentNullException(nameof(httpClient));
        if (_httpClient.BaseAddress == null)
        {
            _httpClient.BaseAddress = new Uri("http://127.0.0.1:8000");
        }
    }

    private async Task EnsureSuccessAsync(HttpResponseMessage response, CancellationToken cancellationToken)
    {
        if (response.IsSuccessStatusCode)
        {
            return;
        }

        try
        {
            var errorResponse = await response.Content.ReadFromJsonAsync<ErrorResponse>(JsonOptions, cancellationToken);
            if (errorResponse?.Error != null)
            {
                throw NexoraApiException.FromErrorResponse(errorResponse, (int)response.StatusCode);
            }
        }
        catch (JsonException)
        {
            // Not a structured ErrorResponse JSON
        }

        var rawBody = await response.Content.ReadAsStringAsync(cancellationToken);
        throw new NexoraApiException(
            message: string.IsNullOrWhiteSpace(rawBody) ? $"HTTP {(int)response.StatusCode} {response.ReasonPhrase}" : rawBody,
            code: "HTTP_ERROR",
            statusCode: (int)response.StatusCode
        );
    }

    public async Task<HealthResponse> GetHealthAsync(CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync("/api/health", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<HealthResponse>(JsonOptions, cancellationToken))!;
    }

    public async Task<LogsResponseDto> GetLogsAsync(int limit = 200, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync($"/api/health/logs?limit={limit}", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<LogsResponseDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<IReadOnlyList<CentralToolItemDto>> GetRegisteredToolsAsync(
        string? source = null,
        string? category = null,
        CancellationToken cancellationToken = default)
    {
        var qs = new List<string>();
        if (!string.IsNullOrWhiteSpace(source)) qs.Add($"source={Uri.EscapeDataString(source)}");
        if (!string.IsNullOrWhiteSpace(category)) qs.Add($"category={Uri.EscapeDataString(category)}");
        var url = qs.Count > 0 ? $"/api/tools?{string.Join("&", qs)}" : "/api/tools";
        var response = await _httpClient.GetAsync(url, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var body = await response.Content.ReadFromJsonAsync<ToolListResponseDto>(JsonOptions, cancellationToken);
        return body?.Tools ?? new List<CentralToolItemDto>();
    }

    public async Task<CentralToolItemDto?> PatchRegisteredToolAsync(
        string toolName,
        CentralToolPatchRequestDto request,
        CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PatchAsJsonAsync(
            $"/api/tools/{Uri.EscapeDataString(toolName)}",
            request,
            JsonOptions,
            cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var body = await response.Content.ReadFromJsonAsync<CentralToolPatchResponseDto>(JsonOptions, cancellationToken);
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
        var response = await _httpClient.GetAsync($"/api/tools/history?{string.Join("&", qs)}", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var body = await response.Content.ReadFromJsonAsync<ToolHistoryResponseDto>(JsonOptions, cancellationToken);
        return body?.Entries ?? new List<ToolExecutionEntryDto>();
    }

    public async Task<LocalModelStatusResponse> GetModelsStatusAsync(CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync("/api/models/status", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<LocalModelStatusResponse>(JsonOptions, cancellationToken))!;
    }

    public async Task<ModelListResponseDto> ListLocalModelsAsync(CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync("/api/models", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<ModelListResponseDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<string> GetActiveModelAsync(CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync("/api/models/active", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var body = await response.Content.ReadFromJsonAsync<SetActiveModelResponse>(JsonOptions, cancellationToken);
        return body?.ActiveModel ?? string.Empty;
    }

    public async Task<bool> SetActiveModelAsync(string modelName, CancellationToken cancellationToken = default)
    {
        var request = new SetActiveModelRequest(modelName);
        var response = await _httpClient.PostAsJsonAsync("/api/models/active", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return response.IsSuccessStatusCode;
    }

    public async Task<AirLLMRegisterResponseDto> RegisterAirLlmModelAsync(string repoId, string compression = "none", int maxSeqLen = 2048, CancellationToken cancellationToken = default)
    {
        var request = new AirLLMRegisterRequestDto(repoId, compression, maxSeqLen);
        var response = await _httpClient.PostAsJsonAsync("/api/models/airllm/register", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<AirLLMRegisterResponseDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<bool> DeleteLocalModelAsync(string modelName, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.DeleteAsync($"/api/models/item?model={Uri.EscapeDataString(modelName)}", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return response.IsSuccessStatusCode;
    }

    public async Task<SetModelsDirectoryResponse> SetModelsDirectoryAsync(string modelsDir, CancellationToken cancellationToken = default)
    {
        var request = new SetModelsDirectoryRequest(modelsDir);
        var response = await _httpClient.PostAsJsonAsync("/api/models/directory", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<SetModelsDirectoryResponse>(JsonOptions, cancellationToken))!;
    }

    public async Task<HuggingFaceRepoFilesResponseDto> ListHuggingFaceFilesAsync(string repoId, string revision = "main", CancellationToken cancellationToken = default)
    {
        var url = $"/api/models/hf/files?repo_id={Uri.EscapeDataString(repoId)}&revision={Uri.EscapeDataString(revision)}";
        var response = await _httpClient.GetAsync(url, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<HuggingFaceRepoFilesResponseDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<ModelDownloadJobDto> StartModelDownloadAsync(string repoId, string filename, string revision = "main", CancellationToken cancellationToken = default)
    {
        var request = new ModelDownloadRequestDto(repoId, filename, revision);
        var response = await _httpClient.PostAsJsonAsync("/api/models/download", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<ModelDownloadJobDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<IReadOnlyList<ModelDownloadJobDto>> ListModelDownloadsAsync(CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync("/api/models/downloads", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return await response.Content.ReadFromJsonAsync<List<ModelDownloadJobDto>>(JsonOptions, cancellationToken)
            ?? new List<ModelDownloadJobDto>();
    }

    public async Task<ModelDownloadJobDto> CancelModelDownloadAsync(string jobId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsync($"/api/models/downloads/{Uri.EscapeDataString(jobId)}/cancel", null, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<ModelDownloadJobDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<ModelProfileListResponse> GetModelProfilesAsync(bool refresh = false, CancellationToken cancellationToken = default)
    {
        var url = refresh ? "/api/models/profiles?refresh=true" : "/api/models/profiles";
        var response = await _httpClient.GetAsync(url, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<ModelProfileListResponse>(JsonOptions, cancellationToken))!;
    }

    public async Task<AgentTask> CreateTaskAsync(string prompt, string? profileId = null, string? executionMode = "auto", CancellationToken cancellationToken = default)
    {
        var request = new TaskCreateRequest(Prompt: prompt, ModelProfileId: profileId, ExecutionMode: executionMode);
        var response = await _httpClient.PostAsJsonAsync("/api/agent/tasks", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var body = await response.Content.ReadFromJsonAsync<TaskResponse>(JsonOptions, cancellationToken);
        return body!.Task;
    }

    public async Task<AgentTask> GetTaskAsync(string taskId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync($"/api/agent/tasks/{taskId}", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var body = await response.Content.ReadFromJsonAsync<TaskResponse>(JsonOptions, cancellationToken);
        return body!.Task;
    }

    public async Task<IReadOnlyList<AgentTask>> ListTasksAsync(CancellationToken cancellationToken = default)
    {
        using var response = await _httpClient.GetAsync("/api/agent/tasks", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return await response.Content.ReadFromJsonAsync<List<AgentTask>>(JsonOptions, cancellationToken)
            ?? new List<AgentTask>();
    }

    public async Task<AgentTask> CancelTaskAsync(string taskId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsync($"/api/agent/tasks/{taskId}/cancel", null, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var body = await response.Content.ReadFromJsonAsync<TaskResponse>(JsonOptions, cancellationToken);
        return body!.Task;
    }

    public async Task<AgentTask> DecideApprovalAsync(string taskId, string approvalId, bool approved, CancellationToken cancellationToken = default)
    {
        var request = new ApprovalDecisionRequest(ApprovalId: approvalId, Approved: approved);
        var response = await _httpClient.PostAsJsonAsync($"/api/agent/tasks/{taskId}/approve", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var body = await response.Content.ReadFromJsonAsync<TaskResponse>(JsonOptions, cancellationToken);
        return body!.Task;
    }

    // Phase 7: Skills and GitHub Discovery
    public async Task<IReadOnlyList<SkillSummaryDto>> ListSkillsAsync(bool enabledOnly = false, string? role = null, CancellationToken cancellationToken = default)
    {
        var url = $"/api/skills?enabled_only={enabledOnly.ToString().ToLowerInvariant()}";
        if (!string.IsNullOrEmpty(role))
        {
            url += $"&role={Uri.EscapeDataString(role)}";
        }
        var response = await _httpClient.GetAsync(url, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var body = await response.Content.ReadFromJsonAsync<List<SkillSummaryDto>>(JsonOptions, cancellationToken);
        return body ?? new List<SkillSummaryDto>();
    }

    public async Task<SkillBundleDto> GetSkillAsync(string skillId, string? version = null, CancellationToken cancellationToken = default)
    {
        var url = $"/api/skills/{Uri.EscapeDataString(skillId)}";
        if (!string.IsNullOrEmpty(version))
        {
            url += $"?version={Uri.EscapeDataString(version)}";
        }
        var response = await _httpClient.GetAsync(url, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<SkillBundleDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<SkillBundleDto> PatchSkillAsync(string skillId, bool? isEnabled = null, string? activeVersion = null, CancellationToken cancellationToken = default)
    {
        var payload = new Dictionary<string, object?>();
        if (isEnabled.HasValue) payload["is_enabled"] = isEnabled.Value;
        if (!string.IsNullOrEmpty(activeVersion)) payload["active_version"] = activeVersion;

        var response = await _httpClient.PatchAsJsonAsync($"/api/skills/{Uri.EscapeDataString(skillId)}", payload, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<SkillBundleDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<bool> DeleteSkillAsync(string skillId, string? version = null, CancellationToken cancellationToken = default)
    {
        var url = $"/api/skills/{Uri.EscapeDataString(skillId)}";
        if (!string.IsNullOrEmpty(version))
        {
            url += $"?version={Uri.EscapeDataString(version)}";
        }
        var response = await _httpClient.DeleteAsync(url, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return true;
    }

    public async Task<IReadOnlyList<SkillDiscoveryCandidateDto>> SearchDiscoveryAsync(string query, int page = 1, int perPage = 10, CancellationToken cancellationToken = default)
    {
        var url = $"/api/skills/discover/search?q={Uri.EscapeDataString(query)}&page={page}&per_page={perPage}";
        var response = await _httpClient.GetAsync(url, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var body = await response.Content.ReadFromJsonAsync<List<SkillDiscoveryCandidateDto>>(JsonOptions, cancellationToken);
        return body ?? new List<SkillDiscoveryCandidateDto>();
    }

    public async Task<SkillDiscoveryCandidateDto> PreviewDiscoveryAsync(string owner, string repo, string branch = "main", string? path = null, CancellationToken cancellationToken = default)
    {
        var url = $"/api/skills/discover/preview?owner={Uri.EscapeDataString(owner)}&repo={Uri.EscapeDataString(repo)}&branch={Uri.EscapeDataString(branch)}";
        if (!string.IsNullOrEmpty(path))
        {
            url += $"&path={Uri.EscapeDataString(path)}";
        }
        var response = await _httpClient.GetAsync(url, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<SkillDiscoveryCandidateDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<SkillBundleDto> InstallSkillAsync(InstallSkillRequestDto request, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsJsonAsync("/api/skills/install", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<SkillBundleDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<SkillBundleDto> ImportSkillFolderAsync(SkillImportFolderRequestDto request, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsJsonAsync("/api/skills/import/folder", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<SkillBundleDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<SkillBundleDto> ImportSkillPasteAsync(SkillImportPasteRequestDto request, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsJsonAsync("/api/skills/import/paste", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<SkillBundleDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<SkillReadmePreviewResponseDto> PreviewSkillReadmeAsync(string owner, string repo, string branch = "main", CancellationToken cancellationToken = default)
    {
        var url = $"/api/skills/preview/readme?owner={Uri.EscapeDataString(owner)}&repo={Uri.EscapeDataString(repo)}&branch={Uri.EscapeDataString(branch)}";
        var response = await _httpClient.GetAsync(url, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<SkillReadmePreviewResponseDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<GitHubRateLimitStatusDto> GetGitHubRateLimitAsync(CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync("/api/skills/discover/rate-limit", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<GitHubRateLimitStatusDto>(JsonOptions, cancellationToken))!;
    }

    // Phase 8: Universal MCP Platform
    public async Task<IReadOnlyList<McpServerRecordDto>> ListMcpServersAsync(CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync("/api/mcp/servers", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<List<McpServerRecordDto>>(JsonOptions, cancellationToken))
            ?? new List<McpServerRecordDto>();
    }

    public async Task<McpServerRecordDto> GetMcpServerAsync(string serverId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync($"/api/mcp/servers/{Uri.EscapeDataString(serverId)}", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<McpServerRecordDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<McpServerRecordDto> RegisterMcpServerAsync(McpServerCreateRequestDto request, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsJsonAsync("/api/mcp/servers", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<McpServerRecordDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<McpServerRecordDto> UpdateMcpServerAsync(string serverId, McpServerUpdateRequestDto request, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PatchAsJsonAsync($"/api/mcp/servers/{Uri.EscapeDataString(serverId)}", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<McpServerRecordDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<bool> DeleteMcpServerAsync(string serverId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.DeleteAsync($"/api/mcp/servers/{Uri.EscapeDataString(serverId)}", cancellationToken);
        return response.IsSuccessStatusCode;
    }

    public async Task<McpServerRecordDto> ApproveMcpServerAsync(string serverId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsync($"/api/mcp/servers/{Uri.EscapeDataString(serverId)}/approve", null, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<McpServerRecordDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<McpInspectionReportDto> InspectMcpManifestAsync(McpServerCreateRequestDto request, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsJsonAsync("/api/mcp/onboard/inspect", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<McpInspectionReportDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<McpTestConnectionResultDto> TestMcpConnectionAsync(McpServerCreateRequestDto request, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsJsonAsync("/api/mcp/onboard/test", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<McpTestConnectionResultDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<McpServerRecordDto> ApproveMcpManifestAsync(McpOnboardApproveRequestDto request, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsJsonAsync("/api/mcp/onboard/approve", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<McpServerRecordDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<McpServerRecordDto> ConnectMcpServerAsync(string serverId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsync($"/api/mcp/servers/{Uri.EscapeDataString(serverId)}/connect", null, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<McpServerRecordDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<McpServerRecordDto> DisconnectMcpServerAsync(string serverId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsync($"/api/mcp/servers/{Uri.EscapeDataString(serverId)}/disconnect", null, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<McpServerRecordDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<McpPingResponseDto> PingMcpServerAsync(string serverId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsync($"/api/mcp/servers/{Uri.EscapeDataString(serverId)}/ping", null, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<McpPingResponseDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<IReadOnlyList<McpVaultItemSummaryDto>> ListMcpVaultSecretsAsync(CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync("/api/mcp/vault", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<List<McpVaultItemSummaryDto>>(JsonOptions, cancellationToken))
            ?? new List<McpVaultItemSummaryDto>();
    }

    public async Task<McpVaultItemSummaryDto> WriteMcpVaultSecretAsync(McpVaultWriteRequestDto request, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsJsonAsync("/api/mcp/vault", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<McpVaultItemSummaryDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<bool> DeleteMcpVaultSecretAsync(string key, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.DeleteAsync($"/api/mcp/vault/{Uri.EscapeDataString(key)}", cancellationToken);
        return response.IsSuccessStatusCode;
    }

    // Phase 9: Browser and Internet Research
    public async Task<IReadOnlyList<SearchResultDto>> SearchWebAsync(string query, int maxResults = 5, CancellationToken cancellationToken = default)
    {
        var req = new ResearchSearchRequestDto { Query = query, MaxResults = maxResults };
        var response = await _httpClient.PostAsJsonAsync("/api/research/search", req, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<List<SearchResultDto>>(JsonOptions, cancellationToken))
            ?? new List<SearchResultDto>();
    }

    public async Task<FetchResultDto> FetchWebpageAsync(string url, bool renderJs = false, bool takeScreenshot = false, CancellationToken cancellationToken = default)
    {
        var req = new ResearchFetchRequestDto { Url = url, RenderJs = renderJs, TakeScreenshot = takeScreenshot };
        var response = await _httpClient.PostAsJsonAsync("/api/research/fetch", req, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<FetchResultDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<IReadOnlyList<ResearchEvidenceDto>> ListTaskEvidenceAsync(string taskId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync($"/api/research/evidence/{Uri.EscapeDataString(taskId)}", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<List<ResearchEvidenceDto>>(JsonOptions, cancellationToken))
            ?? new List<ResearchEvidenceDto>();
    }

    public async Task<ResearchEvidenceDto> GetEvidenceDetailAsync(string taskId, string evidenceId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync($"/api/research/evidence/{Uri.EscapeDataString(taskId)}/{Uri.EscapeDataString(evidenceId)}", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<ResearchEvidenceDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<IReadOnlyList<QuarantineItemDto>> ListQuarantinedDownloadsAsync(string taskId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync($"/api/research/quarantine/{Uri.EscapeDataString(taskId)}", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<List<QuarantineItemDto>>(JsonOptions, cancellationToken))
            ?? new List<QuarantineItemDto>();
    }

    public async Task<bool> DeleteQuarantinedDownloadAsync(string taskId, string filename, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.DeleteAsync($"/api/research/quarantine/{Uri.EscapeDataString(taskId)}/{Uri.EscapeDataString(filename)}", cancellationToken);
        return response.IsSuccessStatusCode;
    }

    // Phase 10: Generated Tools and Sandbox Platform
    public async Task<ToolValidationReportDto> ValidateToolProposalAsync(GeneratedToolProposalDto proposal, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsJsonAsync("/api/sandbox/validate", proposal, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<ToolValidationReportDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<SandboxRunResultDto> RunSandboxTrialAsync(TrialRunRequestDto request, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsJsonAsync("/api/sandbox/trial", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<SandboxRunResultDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<IReadOnlyList<SandboxRunResultDto>> ListSandboxEvidenceAsync(int limit = 50, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync($"/api/sandbox/evidence?limit={limit}", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<List<SandboxRunResultDto>>(JsonOptions, cancellationToken))
            ?? new List<SandboxRunResultDto>();
    }

    public async Task<SandboxRunResultDto> GetSandboxEvidenceAsync(string runId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync($"/api/sandbox/evidence/{Uri.EscapeDataString(runId)}", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<SandboxRunResultDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<IReadOnlyList<GeneratedToolRecordDto>> ListGeneratedToolsAsync(CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync("/api/sandbox/tools", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<List<GeneratedToolRecordDto>>(JsonOptions, cancellationToken))
            ?? new List<GeneratedToolRecordDto>();
    }

    public async Task<GeneratedToolRecordDto> GetGeneratedToolAsync(string toolName, string? version = null, CancellationToken cancellationToken = default)
    {
        var url = string.IsNullOrEmpty(version)
            ? $"/api/sandbox/tools/{Uri.EscapeDataString(toolName)}"
            : $"/api/sandbox/tools/{Uri.EscapeDataString(toolName)}?version={Uri.EscapeDataString(version)}";
        var response = await _httpClient.GetAsync(url, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<GeneratedToolRecordDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<IReadOnlyList<string>> ListGeneratedToolVersionsAsync(string toolName, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync($"/api/sandbox/tools/{Uri.EscapeDataString(toolName)}/versions", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<List<string>>(JsonOptions, cancellationToken))
            ?? new List<string>();
    }

    public async Task<GeneratedToolRecordDto> PromoteToolAsync(ToolPromotionRequestDto request, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsJsonAsync("/api/sandbox/tools/promote", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<GeneratedToolRecordDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<GeneratedToolRecordDto> UpdateGeneratedToolAsync(string toolName, ToolUpdateRequestDto request, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsJsonAsync($"/api/sandbox/tools/{Uri.EscapeDataString(toolName)}/update", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<GeneratedToolRecordDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<bool> DeleteGeneratedToolAsync(string toolName, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.DeleteAsync($"/api/sandbox/tools/{Uri.EscapeDataString(toolName)}", cancellationToken);
        return response.IsSuccessStatusCode;
    }

    // Phase 11: Memory and Persistence Platform
    public async Task<IReadOnlyList<MemoryRecordDto>> ListMemoriesAsync(string? category = null, string? status = null, string? query = null, int limit = 50, CancellationToken cancellationToken = default)
    {
        var url = $"/api/memory/records?limit={limit}";
        if (!string.IsNullOrEmpty(category)) url += $"&category={Uri.EscapeDataString(category)}";
        if (!string.IsNullOrEmpty(status)) url += $"&status={Uri.EscapeDataString(status)}";
        if (!string.IsNullOrEmpty(query)) url += $"&query={Uri.EscapeDataString(query)}";

        var response = await _httpClient.GetAsync(url, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<List<MemoryRecordDto>>(JsonOptions, cancellationToken))
            ?? new List<MemoryRecordDto>();
    }

    public async Task<MemoryRecordDto> CreateMemoryAsync(MemoryProposalDto proposal, bool autoApprove = false, CancellationToken cancellationToken = default)
    {
        var url = $"/api/memory/records?auto_approve={autoApprove.ToString().ToLowerInvariant()}";
        var response = await _httpClient.PostAsJsonAsync(url, proposal, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<MemoryRecordDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<MemoryRecordDto> GetMemoryAsync(string memoryId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync($"/api/memory/records/{Uri.EscapeDataString(memoryId)}", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<MemoryRecordDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<MemoryRecordDto> UpdateMemoryAsync(string memoryId, MemoryUpdateRequestDto request, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PatchAsJsonAsync($"/api/memory/records/{Uri.EscapeDataString(memoryId)}", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<MemoryRecordDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<MemoryRecordDto> ApproveMemoryAsync(string memoryId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsync($"/api/memory/records/{Uri.EscapeDataString(memoryId)}/approve", null, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<MemoryRecordDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<bool> RevokeMemoryAsync(string memoryId, string reason = "Revoked by operator", CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsync($"/api/memory/records/{Uri.EscapeDataString(memoryId)}/revoke?reason={Uri.EscapeDataString(reason)}", null, cancellationToken);
        return response.IsSuccessStatusCode;
    }

    public async Task<bool> DeleteMemoryAsync(string memoryId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.DeleteAsync($"/api/memory/records/{Uri.EscapeDataString(memoryId)}", cancellationToken);
        return response.IsSuccessStatusCode;
    }

    public async Task<IReadOnlyList<MemoryAuditEntryDto>> ListMemoryAuditAsync(string? memoryId = null, int limit = 50, CancellationToken cancellationToken = default)
    {
        var url = $"/api/memory/audit?limit={limit}";
        if (!string.IsNullOrEmpty(memoryId)) url += $"&memory_id={Uri.EscapeDataString(memoryId)}";
        var response = await _httpClient.GetAsync(url, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<List<MemoryAuditEntryDto>>(JsonOptions, cancellationToken))
            ?? new List<MemoryAuditEntryDto>();
    }

    public async Task<MemoryBackupInfoDto> CreateMemoryBackupAsync(CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsync("/api/memory/backup", null, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<MemoryBackupInfoDto>(JsonOptions, cancellationToken))!;
    }

    public async Task<IReadOnlyList<MemoryBackupInfoDto>> ListMemoryBackupsAsync(CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync("/api/memory/backups", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<List<MemoryBackupInfoDto>>(JsonOptions, cancellationToken))
            ?? new List<MemoryBackupInfoDto>();
    }

    public async Task<bool> RestoreMemoryBackupAsync(string backupPath, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsync($"/api/memory/restore?backup_path={Uri.EscapeDataString(backupPath)}", null, cancellationToken);
        return response.IsSuccessStatusCode;
    }

    public async Task<string> ExportMemoriesAsync(string format = "json", CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync($"/api/memory/export?format={Uri.EscapeDataString(format)}", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return await response.Content.ReadAsStringAsync(cancellationToken);
    }

    // Phase 12: Desktop Vision and Interaction Platform
    public async Task<IReadOnlyList<WindowSummaryDto>> ListDesktopWindowsAsync(string? query = null, bool includeShielded = false, CancellationToken cancellationToken = default)
    {
        var url = $"/api/desktop/windows?include_shielded={includeShielded.ToString().ToLowerInvariant()}";
        if (!string.IsNullOrWhiteSpace(query))
        {
            url += $"&query={Uri.EscapeDataString(query)}";
        }
        var response = await _httpClient.GetAsync(url, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var result = await response.Content.ReadFromJsonAsync<List<WindowSummaryDto>>(JsonOptions, cancellationToken);
        return result ?? new List<WindowSummaryDto>();
    }

    public async Task<TargetWindowBindingDto> BindDesktopWindowAsync(int hwnd, CancellationToken cancellationToken = default)
    {
        var payload = new { hwnd };
        var response = await _httpClient.PostAsJsonAsync("/api/desktop/bind", payload, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var result = await response.Content.ReadFromJsonAsync<TargetWindowBindingDto>(JsonOptions, cancellationToken);
        return result ?? throw new InvalidOperationException("Failed to deserialize target window binding.");
    }

    public async Task<TargetWindowBindingDto?> GetActiveDesktopBindingAsync(CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync("/api/desktop/binding", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return await response.Content.ReadFromJsonAsync<TargetWindowBindingDto>(JsonOptions, cancellationToken);
    }

    public async Task<bool> ReleaseDesktopBindingAsync(CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsync("/api/desktop/release", null, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return true;
    }

    public async Task<UIElementNodeDto> InspectDesktopTreeAsync(int? hwnd = null, int maxDepth = 4, CancellationToken cancellationToken = default)
    {
        var url = $"/api/desktop/tree?max_depth={maxDepth}";
        if (hwnd.HasValue)
        {
            url += $"&hwnd={hwnd.Value}";
        }
        var response = await _httpClient.GetAsync(url, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var result = await response.Content.ReadFromJsonAsync<UIElementNodeDto>(JsonOptions, cancellationToken);
        return result ?? throw new InvalidOperationException("Failed to deserialize UI tree.");
    }

    public async Task<ScreenshotEvidenceDto> CaptureDesktopWindowAsync(int? hwnd = null, string taskId = "default_task", CancellationToken cancellationToken = default)
    {
        var url = $"/api/desktop/capture?task_id={Uri.EscapeDataString(taskId)}";
        if (hwnd.HasValue)
        {
            url += $"&hwnd={hwnd.Value}";
        }
        var response = await _httpClient.PostAsync(url, null, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var result = await response.Content.ReadFromJsonAsync<ScreenshotEvidenceDto>(JsonOptions, cancellationToken);
        return result ?? throw new InvalidOperationException("Failed to deserialize screenshot evidence.");
    }

    public async Task<DesktopActionResultDto> ExecuteDesktopActionAsync(DesktopActionRequestDto request, string taskId = "default_task", CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsJsonAsync($"/api/desktop/actions?task_id={Uri.EscapeDataString(taskId)}", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var result = await response.Content.ReadFromJsonAsync<DesktopActionResultDto>(JsonOptions, cancellationToken);
        return result ?? throw new InvalidOperationException("Failed to deserialize desktop action result.");
    }

    public async Task<bool> TriggerEmergencyStopAsync(string reason = "Operator emergency stop", CancellationToken cancellationToken = default)
    {
        var payload = new { reason };
        var response = await _httpClient.PostAsJsonAsync("/api/desktop/emergency-stop", payload, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return true;
    }

    public async Task<bool> ResetEmergencyStopAsync(CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsync("/api/desktop/emergency-stop/reset", null, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return true;
    }

    public async Task<IReadOnlyList<ScreenshotEvidenceDto>> ListDesktopEvidenceAsync(string? taskId = null, CancellationToken cancellationToken = default)
    {
        var url = "/api/desktop/evidence";
        if (!string.IsNullOrWhiteSpace(taskId))
        {
            url += $"?task_id={Uri.EscapeDataString(taskId)}";
        }
        var response = await _httpClient.GetAsync(url, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var result = await response.Content.ReadFromJsonAsync<List<ScreenshotEvidenceDto>>(JsonOptions, cancellationToken);
        return result ?? new List<ScreenshotEvidenceDto>();
    }

    public async Task<AutonomousSessionStateDto> StartAutonomousSessionAsync(AutonomousSessionConfigDto config, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsJsonAsync("/api/desktop/autonomy/start", config, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var result = await response.Content.ReadFromJsonAsync<AutonomousSessionStateDto>(JsonOptions, cancellationToken);
        return result ?? new AutonomousSessionStateDto();
    }

    public async Task<AutonomousStepResultDto> ExecuteAutonomousStepAsync(string sessionId, DesktopActionRequestDto? action = null, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsJsonAsync($"/api/desktop/autonomy/{Uri.EscapeDataString(sessionId)}/step", action, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var result = await response.Content.ReadFromJsonAsync<AutonomousStepResultDto>(JsonOptions, cancellationToken);
        return result ?? new AutonomousStepResultDto();
    }

    public async Task<AutonomousSessionStateDto> PauseAutonomousSessionAsync(string sessionId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsync($"/api/desktop/autonomy/{Uri.EscapeDataString(sessionId)}/pause", null, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var result = await response.Content.ReadFromJsonAsync<AutonomousSessionStateDto>(JsonOptions, cancellationToken);
        return result ?? new AutonomousSessionStateDto();
    }

    public async Task<AutonomousSessionStateDto> ResumeAutonomousSessionAsync(string sessionId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsync($"/api/desktop/autonomy/{Uri.EscapeDataString(sessionId)}/resume", null, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var result = await response.Content.ReadFromJsonAsync<AutonomousSessionStateDto>(JsonOptions, cancellationToken);
        return result ?? new AutonomousSessionStateDto();
    }

    public async Task<AutonomousSessionStateDto> StopAutonomousSessionAsync(string sessionId, string reason = "Stopped by operator", CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsync($"/api/desktop/autonomy/{Uri.EscapeDataString(sessionId)}/stop?reason={Uri.EscapeDataString(reason)}", null, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var result = await response.Content.ReadFromJsonAsync<AutonomousSessionStateDto>(JsonOptions, cancellationToken);
        return result ?? new AutonomousSessionStateDto();
    }

    public async Task<AutonomousSessionStateDto> GetAutonomousSessionAsync(string sessionId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync($"/api/desktop/autonomy/{Uri.EscapeDataString(sessionId)}", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var result = await response.Content.ReadFromJsonAsync<AutonomousSessionStateDto>(JsonOptions, cancellationToken);
        return result ?? new AutonomousSessionStateDto();
    }

    // Phase 13: Scheduler and Background Work
    public async Task<IReadOnlyList<ScheduleDto>> ListSchedulesAsync(string? status = null, CancellationToken cancellationToken = default)
    {
        var url = "/api/scheduler/schedules";
        if (!string.IsNullOrEmpty(status))
        {
            url += $"?status={Uri.EscapeDataString(status)}";
        }
        var response = await _httpClient.GetAsync(url, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var result = await response.Content.ReadFromJsonAsync<List<ScheduleDto>>(JsonOptions, cancellationToken);
        return result ?? new List<ScheduleDto>();
    }

    public async Task<ScheduleDto> CreateScheduleAsync(ScheduleCreateRequest request, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsJsonAsync("/api/scheduler/schedules", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var result = await response.Content.ReadFromJsonAsync<ScheduleDto>(JsonOptions, cancellationToken);
        return result ?? throw new InvalidOperationException("Failed to deserialize created schedule.");
    }

    public async Task<ScheduleDto> GetScheduleAsync(string scheduleId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync($"/api/scheduler/schedules/{Uri.EscapeDataString(scheduleId)}", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var result = await response.Content.ReadFromJsonAsync<ScheduleDto>(JsonOptions, cancellationToken);
        return result ?? throw new InvalidOperationException("Failed to deserialize schedule.");
    }

    public async Task<ScheduleDto> UpdateScheduleAsync(string scheduleId, ScheduleUpdateRequest request, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PatchAsJsonAsync($"/api/scheduler/schedules/{Uri.EscapeDataString(scheduleId)}", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var result = await response.Content.ReadFromJsonAsync<ScheduleDto>(JsonOptions, cancellationToken);
        return result ?? throw new InvalidOperationException("Failed to deserialize updated schedule.");
    }

    public async Task<ScheduleDto> PauseScheduleAsync(string scheduleId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsync($"/api/scheduler/schedules/{Uri.EscapeDataString(scheduleId)}/pause", null, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var result = await response.Content.ReadFromJsonAsync<ScheduleDto>(JsonOptions, cancellationToken);
        return result ?? throw new InvalidOperationException("Failed to deserialize paused schedule.");
    }

    public async Task<ScheduleDto> ResumeScheduleAsync(string scheduleId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsync($"/api/scheduler/schedules/{Uri.EscapeDataString(scheduleId)}/resume", null, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var result = await response.Content.ReadFromJsonAsync<ScheduleDto>(JsonOptions, cancellationToken);
        return result ?? throw new InvalidOperationException("Failed to deserialize resumed schedule.");
    }

    public async Task<bool> DeleteScheduleAsync(string scheduleId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.DeleteAsync($"/api/scheduler/schedules/{Uri.EscapeDataString(scheduleId)}", cancellationToken);
        return response.IsSuccessStatusCode;
    }

    public async Task<ScheduleRunDto> TriggerScheduleAsync(string scheduleId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsync($"/api/scheduler/schedules/{Uri.EscapeDataString(scheduleId)}/trigger", null, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var result = await response.Content.ReadFromJsonAsync<ScheduleRunDto>(JsonOptions, cancellationToken);
        return result ?? throw new InvalidOperationException("Failed to deserialize triggered schedule run.");
    }

    public async Task<IReadOnlyList<ScheduleRunDto>> ListScheduleRunsAsync(string? scheduleId = null, string? status = null, int limit = 50, CancellationToken cancellationToken = default)
    {
        var url = $"/api/scheduler/runs?limit={limit}";
        if (!string.IsNullOrEmpty(scheduleId))
        {
            url += $"&schedule_id={Uri.EscapeDataString(scheduleId)}";
        }
        if (!string.IsNullOrEmpty(status))
        {
            url += $"&status={Uri.EscapeDataString(status)}";
        }
        var response = await _httpClient.GetAsync(url, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var result = await response.Content.ReadFromJsonAsync<List<ScheduleRunDto>>(JsonOptions, cancellationToken);
        return result ?? new List<ScheduleRunDto>();
    }

    // Phase 15: Chat-First Experience and Conversations

    public async Task<IReadOnlyList<Conversation>> ListConversationsAsync(CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync("/api/conversations", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var body = await response.Content.ReadFromJsonAsync<ConversationListResponse>(JsonOptions, cancellationToken);
        return body?.Conversations ?? new List<Conversation>();
    }

    public async Task<Conversation> CreateConversationAsync(string? title = null, CancellationToken cancellationToken = default)
    {
        var request = new ConversationCreateRequest(title);
        var response = await _httpClient.PostAsJsonAsync("/api/conversations", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var body = await response.Content.ReadFromJsonAsync<ConversationResponse>(JsonOptions, cancellationToken);
        return body?.Conversation ?? throw new InvalidOperationException("Failed to deserialize created conversation.");
    }

    public async Task<Conversation> GetConversationAsync(string conversationId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync($"/api/conversations/{Uri.EscapeDataString(conversationId)}", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var body = await response.Content.ReadFromJsonAsync<ConversationResponse>(JsonOptions, cancellationToken);
        return body?.Conversation ?? throw new InvalidOperationException("Failed to deserialize conversation.");
    }

    public async Task<bool> DeleteConversationAsync(string conversationId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.DeleteAsync($"/api/conversations/{Uri.EscapeDataString(conversationId)}", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return response.IsSuccessStatusCode;
    }

    public async Task<ConversationMessageResponse> SendChatMessageAsync(string conversationId, string content, ChatMode mode = ChatMode.Auto, string? modelOverride = null, CancellationToken cancellationToken = default)
    {
        var request = new ConversationMessageRequest(content, mode, modelOverride);
        var response = await _httpClient.PostAsJsonAsync($"/api/conversations/{Uri.EscapeDataString(conversationId)}/messages", request, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var body = await response.Content.ReadFromJsonAsync<ConversationMessageResponse>(JsonOptions, cancellationToken);
        return body ?? throw new InvalidOperationException("Failed to deserialize message response.");
    }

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
            Content = JsonContent.Create(payload, options: JsonOptions)
        };
        using var response = await _httpClient.SendAsync(req, HttpCompletionOption.ResponseHeadersRead, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);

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
            var json = line.Substring(5).Trim();
            if (string.IsNullOrEmpty(json)) continue;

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
                finalResponse = JsonSerializer.Deserialize<ConversationMessageResponse>(json, JsonOptions);
            }
        }

        return finalResponse ?? throw new InvalidOperationException("Streaming response ended without a final message.");
    }

    public async Task<bool> CancelChatGenerationAsync(string conversationId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsync(
            $"/api/conversations/{Uri.EscapeDataString(conversationId)}/cancel",
            content: null,
            cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return response.IsSuccessStatusCode;
    }

    public async Task<WorkItemActionResponse> ConfirmWorkItemAsync(
        string conversationId,
        string workItemId,
        bool approved = true,
        Dictionary<string, object>? payload = null,
        CancellationToken cancellationToken = default)
    {
        var req = new WorkItemActionRequest(approved, payload);
        var response = await _httpClient.PostAsJsonAsync(
            $"/api/conversations/{Uri.EscapeDataString(conversationId)}/work-items/{Uri.EscapeDataString(workItemId)}/confirm",
            req,
            JsonOptions,
            cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        var body = await response.Content.ReadFromJsonAsync<WorkItemActionResponse>(JsonOptions, cancellationToken);
        return body ?? throw new InvalidOperationException("Failed to deserialize work-item action response.");
    }

    // Hybrid RAG & Multi-Tier Cache

    public async Task<RagStatusDto> GetRagStatusAsync(CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync("/api/rag/status", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<RagStatusDto>(JsonOptions, cancellationToken))
            ?? new RagStatusDto();
    }

    public async Task<RagModelConfigDto> GetRagModelAsync(CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync("/api/rag/model", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<RagModelConfigDto>(JsonOptions, cancellationToken))
            ?? new RagModelConfigDto();
    }

    public async Task<RagModelConfigDto> SetRagModelAsync(string model, bool reembedExisting = true, CancellationToken cancellationToken = default)
    {
        var payload = new { model, reembed_existing = reembedExisting };
        var response = await _httpClient.PostAsJsonAsync("/api/rag/model", payload, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<RagModelConfigDto>(JsonOptions, cancellationToken))
            ?? new RagModelConfigDto { Model = model };
    }

    public async Task<IReadOnlyList<RagDocumentDto>> ListRagDocumentsAsync(string? sourceType = null, string? query = null, int limit = 100, CancellationToken cancellationToken = default)
    {
        var url = $"/api/rag/documents?limit={limit}";
        if (!string.IsNullOrWhiteSpace(sourceType)) url += $"&source_type={Uri.EscapeDataString(sourceType)}";
        if (!string.IsNullOrWhiteSpace(query)) url += $"&query={Uri.EscapeDataString(query)}";
        var response = await _httpClient.GetAsync(url, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<List<RagDocumentDto>>(JsonOptions, cancellationToken))
            ?? new List<RagDocumentDto>();
    }

    public async Task<RagIngestResultDto> IngestRagFileAsync(string path, bool force = false, CancellationToken cancellationToken = default)
    {
        var payload = new { path, force };
        var response = await _httpClient.PostAsJsonAsync("/api/rag/ingest/file", payload, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<RagIngestResultDto>(JsonOptions, cancellationToken))
            ?? new RagIngestResultDto();
    }

    public async Task<RagDirectoryIngestResultDto> IngestRagDirectoryAsync(string path, string fileGlob = "*", bool recursive = true, bool force = false, CancellationToken cancellationToken = default)
    {
        var payload = new { path, file_glob = fileGlob, recursive, force };
        var response = await _httpClient.PostAsJsonAsync("/api/rag/ingest/directory", payload, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<RagDirectoryIngestResultDto>(JsonOptions, cancellationToken))
            ?? new RagDirectoryIngestResultDto();
    }

    public async Task<RagQueryResponseDto> QueryRagAsync(string query, int topK = 6, string[]? sourceTypes = null, CancellationToken cancellationToken = default)
    {
        var payload = new { query, top_k = topK, source_types = sourceTypes };
        var response = await _httpClient.PostAsJsonAsync("/api/rag/query", payload, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<RagQueryResponseDto>(JsonOptions, cancellationToken))
            ?? new RagQueryResponseDto { Query = query };
    }

    public async Task<bool> DeleteRagDocumentAsync(string docId, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.DeleteAsync($"/api/rag/documents/{Uri.EscapeDataString(docId)}", cancellationToken);
        return response.IsSuccessStatusCode;
    }

    public async Task<bool> ReindexConversationsRagAsync(CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsync("/api/rag/reindex/conversations", null, cancellationToken);
        return response.IsSuccessStatusCode;
    }

    public async Task<CacheStatsDto> GetCacheStatsAsync(CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.GetAsync("/api/cache/stats", cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<CacheStatsDto>(JsonOptions, cancellationToken))
            ?? new CacheStatsDto();
    }

    public async Task<CacheActionResponseDto> ClearCacheAsync(string? @namespace = null, CancellationToken cancellationToken = default)
    {
        var payload = new { @namespace };
        var response = await _httpClient.PostAsJsonAsync("/api/cache/clear", payload, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<CacheActionResponseDto>(JsonOptions, cancellationToken))
            ?? new CacheActionResponseDto();
    }

    public async Task<CacheActionResponseDto> PruneCacheAsync(CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsync("/api/cache/prune", null, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<CacheActionResponseDto>(JsonOptions, cancellationToken))
            ?? new CacheActionResponseDto();
    }
}
