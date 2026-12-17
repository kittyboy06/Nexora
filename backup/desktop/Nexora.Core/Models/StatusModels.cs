using System;
using System.Collections.Generic;
using System.Text.Json.Serialization;

namespace Nexora.Desktop.Models;

public record HealthResponse(
    [property: JsonPropertyName("status")] string Status,
    [property: JsonPropertyName("app_name")] string AppName = "NEXORA",
    [property: JsonPropertyName("version")] string Version = "0.1.0",
    [property: JsonPropertyName("environment")] string Environment = "production",
    [property: JsonPropertyName("timestamp")] DateTimeOffset? Timestamp = null
);

public record LogsResponseDto(
    [property: JsonPropertyName("log_file")] string LogFile,
    [property: JsonPropertyName("count")] int Count,
    [property: JsonPropertyName("lines")] List<string> Lines
);

public record LocalModelStatusResponse(
    [property: JsonPropertyName("ready")] bool Ready,
    [property: JsonPropertyName("model_available")] bool ModelAvailable,
    [property: JsonPropertyName("active_model")] string ActiveModel,
    [property: JsonPropertyName("loaded_model")] string? LoadedModel = null,
    [property: JsonPropertyName("models_dir")] string ModelsDir = "",
    [property: JsonPropertyName("accel_backend")] string AccelBackend = "cpu",
    [property: JsonPropertyName("installed_models")] List<string>? InstalledModels = null,
    [property: JsonPropertyName("error")] string? Error = null,
    [property: JsonPropertyName("airllm_ready")] bool AirllmReady = false,
    [property: JsonPropertyName("airllm_error")] string? AirllmError = null,
    [property: JsonPropertyName("checked_at")] DateTimeOffset? CheckedAt = null
);

public record LocalModelItemDto(
    [property: JsonPropertyName("name")] string Name,
    [property: JsonPropertyName("filename")] string Filename,
    [property: JsonPropertyName("path")] string Path,
    [property: JsonPropertyName("size_bytes")] long? SizeBytes = null,
    [property: JsonPropertyName("modified_at")] string? ModifiedAt = null,
    [property: JsonPropertyName("digest")] string? Digest = null,
    [property: JsonPropertyName("repo_id")] string? RepoId = null,
    [property: JsonPropertyName("quantization")] string? Quantization = null,
    [property: JsonPropertyName("shard_count")] int ShardCount = 1,
    [property: JsonPropertyName("is_active")] bool IsActive = false,
    [property: JsonPropertyName("is_loaded")] bool IsLoaded = false,
    [property: JsonPropertyName("runtime")] string Runtime = "gguf",
    [property: JsonPropertyName("compression")] string? Compression = null
)
{
    public string RuntimeBadge => string.Equals(Runtime, "airllm", StringComparison.OrdinalIgnoreCase) ? "AIRLLM" : "GGUF";
    public bool CanActivateOrLoad => !IsActive || !IsLoaded;
    public string ActionButtonLabel => !IsActive ? "Activate" : "Load";
    public string SizeDisplay => ByteFormat.FormatSize(SizeBytes) is { Length: > 0 } s ? s : "—";
    public string QuantDisplay => !string.IsNullOrWhiteSpace(Quantization) ? Quantization! : (!string.IsNullOrWhiteSpace(Compression) ? Compression! : "—");
    public string ShortDigest => string.IsNullOrWhiteSpace(Digest) ? "Not recorded" : (Digest.Length > 16 ? $"{Digest[..12]}..." : Digest);
    public string HeroStatusLabel => IsLoaded ? "Loaded in runtime" : "Active · Not loaded yet";
    public string HeroActionLabel => IsLoaded ? "Reload" : "Load";
    public string StatusLabel => IsLoaded ? "Loaded" : (IsActive ? "Active" : "Standby");
}

public record ModelListResponseDto(
    [property: JsonPropertyName("models")] List<LocalModelItemDto> Models,
    [property: JsonPropertyName("count")] int Count,
    [property: JsonPropertyName("models_dir")] string ModelsDir
);

public record ModelProfileStatus(
    [property: JsonPropertyName("profile_id")] string ProfileId,
    [property: JsonPropertyName("model")] string Model,
    [property: JsonPropertyName("specialties")] List<string> Specialties,
    [property: JsonPropertyName("system_instruction")] string SystemInstruction = "",
    [property: JsonPropertyName("role")] string Role = "planner",
    [property: JsonPropertyName("enabled")] bool Enabled = true,
    [property: JsonPropertyName("installed")] bool Installed = false
);

public record ModelProfileListResponse(
    [property: JsonPropertyName("profiles")] List<ModelProfileStatus> Profiles,
    [property: JsonPropertyName("count")] int Count
);

public record ErrorDetail(
    [property: JsonPropertyName("code")] string Code,
    [property: JsonPropertyName("message")] string Message,
    [property: JsonPropertyName("details")] object? Details = null
);

public record ErrorResponse(
    [property: JsonPropertyName("error")] ErrorDetail Error
);

public record SetActiveModelRequest(
    [property: JsonPropertyName("model")] string Model
);

public record SetActiveModelResponse(
    [property: JsonPropertyName("status")] string Status,
    [property: JsonPropertyName("active_model")] string ActiveModel,
    [property: JsonPropertyName("loaded")] bool Loaded = false,
    [property: JsonPropertyName("accel_backend")] string AccelBackend = "cpu",
    [property: JsonPropertyName("active_runtime")] string ActiveRuntime = "gguf"
);

public record AirLLMRegisterRequestDto(
    [property: JsonPropertyName("repo_id")] string RepoId,
    [property: JsonPropertyName("compression")] string Compression = "none",
    [property: JsonPropertyName("max_seq_len")] int MaxSeqLen = 2048
);

public record AirLLMRegisterResponseDto(
    [property: JsonPropertyName("status")] string Status,
    [property: JsonPropertyName("model")] LocalModelItemDto Model,
    [property: JsonPropertyName("warning")] string? Warning = null
);

public record SetModelsDirectoryRequest(
    [property: JsonPropertyName("models_dir")] string ModelsDir
);

public record SetModelsDirectoryResponse(
    [property: JsonPropertyName("status")] string Status,
    [property: JsonPropertyName("models_dir")] string ModelsDir,
    [property: JsonPropertyName("model_count")] int ModelCount
);

public record HuggingFaceFileEntryDto(
    [property: JsonPropertyName("filename")] string Filename,
    [property: JsonPropertyName("size_bytes")] long? SizeBytes = null,
    [property: JsonPropertyName("sha256")] string? Sha256 = null,
    [property: JsonPropertyName("quantization")] string? Quantization = null,
    [property: JsonPropertyName("shard_files")] List<string>? ShardFiles = null
)
{
    public string SizeDisplay => ByteFormat.FormatSize(SizeBytes);
}

public record HuggingFaceRepoFilesResponseDto(
    [property: JsonPropertyName("repo_id")] string RepoId,
    [property: JsonPropertyName("revision")] string Revision,
    [property: JsonPropertyName("files")] List<HuggingFaceFileEntryDto> Files
);

public record ModelDownloadRequestDto(
    [property: JsonPropertyName("repo_id")] string RepoId,
    [property: JsonPropertyName("filename")] string Filename,
    [property: JsonPropertyName("revision")] string Revision = "main"
);

public record ModelDownloadJobDto(
    [property: JsonPropertyName("job_id")] string JobId,
    [property: JsonPropertyName("repo_id")] string RepoId,
    [property: JsonPropertyName("filename")] string Filename,
    [property: JsonPropertyName("revision")] string Revision,
    [property: JsonPropertyName("status")] string Status,
    [property: JsonPropertyName("bytes_downloaded")] long BytesDownloaded = 0,
    [property: JsonPropertyName("total_bytes")] long? TotalBytes = null,
    [property: JsonPropertyName("progress_percent")] double ProgressPercent = 0.0,
    [property: JsonPropertyName("error_message")] string? ErrorMessage = null,
    [property: JsonPropertyName("model_name")] string? ModelName = null,
    [property: JsonPropertyName("speed_bps")] double SpeedBps = 0.0
)
{
    public bool IsActive =>
        string.Equals(Status, "queued", StringComparison.OrdinalIgnoreCase)
        || string.Equals(Status, "downloading", StringComparison.OrdinalIgnoreCase)
        || string.Equals(Status, "verifying", StringComparison.OrdinalIgnoreCase);

    public bool CanCancel => IsActive;

    public bool HasError => !string.IsNullOrWhiteSpace(ErrorMessage);

    public string ProgressDisplay => $"{ProgressPercent:0.#}%";

    public string SpeedDisplay => SpeedBps > 0 && string.Equals(Status, "downloading", StringComparison.OrdinalIgnoreCase)
        ? $"{ByteFormat.FormatSize((long)SpeedBps)}/s"
        : string.Empty;

    public string SizeProgressDisplay => TotalBytes is > 0
        ? $"{ByteFormat.FormatSize(BytesDownloaded)} / {ByteFormat.FormatSize(TotalBytes.Value)}"
        : (BytesDownloaded > 0 ? ByteFormat.FormatSize(BytesDownloaded) : string.Empty);

    public string StatusSummaryDisplay
    {
        get
        {
            var statusLabel = Status?.ToLowerInvariant() switch
            {
                "queued" => "Queued",
                "downloading" => "Downloading",
                "verifying" => "Verifying SHA-256",
                "ready" => "Ready",
                "cancelled" => "Cancelled",
                "failed" => "Failed",
                _ => Status ?? string.Empty
            };

            var parts = new List<string> { statusLabel };
            if (!string.IsNullOrEmpty(SizeProgressDisplay))
            {
                parts.Add(SizeProgressDisplay);
            }
            if (!string.IsNullOrEmpty(SpeedDisplay))
            {
                parts.Add(SpeedDisplay);
            }
            return string.Join(" · ", parts);
        }
    }
}

internal static class ByteFormat
{
    internal static string FormatSize(long? bytes)
    {
        if (bytes is null or < 0) return string.Empty;
        double value = bytes.Value;
        string[] units = { "B", "KB", "MB", "GB", "TB" };
        int idx = 0;
        while (value >= 1024 && idx < units.Length - 1)
        {
            value /= 1024;
            idx++;
        }
        return idx == 0 ? $"{value:0} {units[idx]}" : $"{value:0.##} {units[idx]}";
    }
}

public enum AppThemeMode
{
    SystemDefault = 0,
    Light = 1,
    Dark = 2
}
