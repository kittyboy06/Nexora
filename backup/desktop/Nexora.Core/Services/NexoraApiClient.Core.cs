using System;
using System.Collections.Generic;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;
using Nexora.Desktop.Models;

namespace Nexora.Desktop.Services;

public partial class NexoraApiClient : INexoraApiClient
{
    private readonly HttpClient _httpClient;

    public NexoraApiClient(HttpClient httpClient)
    {
        _httpClient = httpClient ?? throw new ArgumentNullException(nameof(httpClient));
        if (_httpClient.BaseAddress == null)
        {
            _httpClient.BaseAddress = new Uri("http://127.0.0.1:8000");
        }
    }

    // Health, Logs & Local Models

    public Task<HealthResponse> GetHealthAsync(CancellationToken cancellationToken = default)
        => ApiHttpHelper.GetAsync<HealthResponse>(_httpClient, "/api/health", cancellationToken);

    public Task<LogsResponseDto> GetLogsAsync(int limit = 200, CancellationToken cancellationToken = default)
        => ApiHttpHelper.GetAsync<LogsResponseDto>(_httpClient, $"/api/health/logs?limit={limit}", cancellationToken);

    public Task<LocalModelStatusResponse> GetModelsStatusAsync(CancellationToken cancellationToken = default)
        => ApiHttpHelper.GetAsync<LocalModelStatusResponse>(_httpClient, "/api/models/status", cancellationToken);

    public Task<ModelListResponseDto> ListLocalModelsAsync(CancellationToken cancellationToken = default)
        => ApiHttpHelper.GetAsync<ModelListResponseDto>(_httpClient, "/api/models", cancellationToken);

    public Task<bool> SetActiveModelAsync(string modelName, CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostJsonSuccessAsync(_httpClient, "/api/models/active", new SetActiveModelRequest(modelName), cancellationToken);

    public Task<AirLLMRegisterResponseDto> RegisterAirLlmModelAsync(
        string repoId,
        string compression = "none",
        int maxSeqLen = 2048,
        CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostJsonAsync<AirLLMRegisterRequestDto, AirLLMRegisterResponseDto>(
            _httpClient,
            "/api/models/airllm/register",
            new AirLLMRegisterRequestDto(repoId, compression, maxSeqLen),
            cancellationToken);

    public Task<bool> DeleteLocalModelAsync(string modelName, CancellationToken cancellationToken = default)
        => ApiHttpHelper.DeleteSuccessAsync(_httpClient, $"/api/models/item?model={Uri.EscapeDataString(modelName)}", cancellationToken);

    public Task<SetModelsDirectoryResponse> SetModelsDirectoryAsync(string modelsDir, CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostJsonAsync<SetModelsDirectoryRequest, SetModelsDirectoryResponse>(
            _httpClient,
            "/api/models/directory",
            new SetModelsDirectoryRequest(modelsDir),
            cancellationToken);

    public Task<HuggingFaceRepoFilesResponseDto> ListHuggingFaceFilesAsync(
        string repoId,
        string revision = "main",
        CancellationToken cancellationToken = default)
        => ApiHttpHelper.GetAsync<HuggingFaceRepoFilesResponseDto>(
            _httpClient,
            $"/api/models/hf/files?repo_id={Uri.EscapeDataString(repoId)}&revision={Uri.EscapeDataString(revision)}",
            cancellationToken);

    public Task<ModelDownloadJobDto> StartModelDownloadAsync(
        string repoId,
        string filename,
        string revision = "main",
        CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostJsonAsync<ModelDownloadRequestDto, ModelDownloadJobDto>(
            _httpClient,
            "/api/models/download",
            new ModelDownloadRequestDto(repoId, filename, revision),
            cancellationToken);

    public async Task<IReadOnlyList<ModelDownloadJobDto>> ListModelDownloadsAsync(CancellationToken cancellationToken = default)
        => await ApiHttpHelper.GetListAsync<ModelDownloadJobDto>(_httpClient, "/api/models/downloads", cancellationToken);

    public Task<ModelDownloadJobDto> CancelModelDownloadAsync(string jobId, CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostEmptyAsync<ModelDownloadJobDto>(
            _httpClient,
            $"/api/models/downloads/{Uri.EscapeDataString(jobId)}/cancel",
            cancellationToken);

    public Task<ModelProfileListResponse> GetModelProfilesAsync(bool refresh = false, CancellationToken cancellationToken = default)
        => ApiHttpHelper.GetAsync<ModelProfileListResponse>(
            _httpClient,
            refresh ? "/api/models/profiles?refresh=true" : "/api/models/profiles",
            cancellationToken);

    // Emergency Stop (Global Desktop Automation Kill Switch)

    public Task<bool> TriggerEmergencyStopAsync(string reason = "Operator emergency stop", CancellationToken cancellationToken = default)
        => ApiHttpHelper.PostJsonSuccessAsync(_httpClient, "/api/desktop/emergency-stop", new { reason }, cancellationToken);
}
