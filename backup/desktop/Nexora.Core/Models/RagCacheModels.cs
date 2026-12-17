using System.Collections.Generic;
using System.Text.Json.Serialization;

namespace Nexora.Desktop.Models;

public class RagStatusDto
{
    [JsonPropertyName("db_path")]
    public string DbPath { get; set; } = string.Empty;

    [JsonPropertyName("embedder_id")]
    public string EmbedderId { get; set; } = string.Empty;

    [JsonPropertyName("dimension")]
    public int Dimension { get; set; }

    [JsonPropertyName("rag_model")]
    public string RagModel { get; set; } = string.Empty;

    [JsonPropertyName("is_custom_model")]
    public bool IsCustomModel { get; set; }

    [JsonPropertyName("document_count")]
    public int DocumentCount { get; set; }

    [JsonPropertyName("chunk_count")]
    public int ChunkCount { get; set; }

    [JsonPropertyName("total_chars")]
    public long TotalChars { get; set; }

    [JsonPropertyName("by_source_type")]
    public Dictionary<string, int> BySourceType { get; set; } = new();
}

public class RagDocumentDto
{
    [JsonPropertyName("doc_id")]
    public string DocId { get; set; } = string.Empty;

    [JsonPropertyName("source_type")]
    public string SourceType { get; set; } = string.Empty;

    [JsonPropertyName("source_id")]
    public string SourceId { get; set; } = string.Empty;

    [JsonPropertyName("title")]
    public string Title { get; set; } = string.Empty;

    [JsonPropertyName("chunk_count")]
    public int ChunkCount { get; set; }

    [JsonPropertyName("total_chars")]
    public long TotalChars { get; set; }

    [JsonPropertyName("updated_at")]
    public string UpdatedAt { get; set; } = string.Empty;
}

public class RagSearchHitDto
{
    [JsonPropertyName("chunk_id")]
    public string ChunkId { get; set; } = string.Empty;

    [JsonPropertyName("doc_id")]
    public string DocId { get; set; } = string.Empty;

    [JsonPropertyName("source_type")]
    public string SourceType { get; set; } = string.Empty;

    [JsonPropertyName("source_id")]
    public string SourceId { get; set; } = string.Empty;

    [JsonPropertyName("title")]
    public string Title { get; set; } = string.Empty;

    [JsonPropertyName("start_line")]
    public int? StartLine { get; set; }

    [JsonPropertyName("end_line")]
    public int? EndLine { get; set; }

    [JsonPropertyName("section_title")]
    public string SectionTitle { get; set; } = string.Empty;

    [JsonPropertyName("text")]
    public string Text { get; set; } = string.Empty;

    [JsonPropertyName("score")]
    public double Score { get; set; }
}

public class RagQueryResponseDto
{
    [JsonPropertyName("query")]
    public string Query { get; set; } = string.Empty;

    [JsonPropertyName("count")]
    public int Count { get; set; }

    [JsonPropertyName("cache_hit")]
    public bool CacheHit { get; set; }

    [JsonPropertyName("hits")]
    public List<RagSearchHitDto> Hits { get; set; } = new();
}

public class RagIngestResultDto
{
    [JsonPropertyName("doc_id")]
    public string DocId { get; set; } = string.Empty;

    [JsonPropertyName("source_type")]
    public string SourceType { get; set; } = string.Empty;

    [JsonPropertyName("source_id")]
    public string SourceId { get; set; } = string.Empty;

    [JsonPropertyName("title")]
    public string Title { get; set; } = string.Empty;

    [JsonPropertyName("chunk_count")]
    public int ChunkCount { get; set; }

    [JsonPropertyName("total_chars")]
    public long TotalChars { get; set; }

    [JsonPropertyName("skipped_unchanged")]
    public bool SkippedUnchanged { get; set; }

    [JsonPropertyName("from_cache")]
    public bool FromCache { get; set; }
}

public class RagDirectoryIngestResultDto
{
    [JsonPropertyName("directory")]
    public string Directory { get; set; } = string.Empty;

    [JsonPropertyName("files_scanned")]
    public int FilesScanned { get; set; }

    [JsonPropertyName("files_indexed")]
    public int FilesIndexed { get; set; }

    [JsonPropertyName("files_skipped_unchanged")]
    public int FilesSkippedUnchanged { get; set; }

    [JsonPropertyName("files_failed")]
    public int FilesFailed { get; set; }

    [JsonPropertyName("total_chunks")]
    public int TotalChunks { get; set; }
}

public class CacheNamespaceStatsDto
{
    [JsonPropertyName("namespace")]
    public string Namespace { get; set; } = string.Empty;

    [JsonPropertyName("entries")]
    public int Entries { get; set; }

    [JsonPropertyName("total_bytes")]
    public long TotalBytes { get; set; }

    [JsonPropertyName("l1_hits")]
    public int L1Hits { get; set; }

    [JsonPropertyName("l2_hits")]
    public int L2Hits { get; set; }

    [JsonPropertyName("misses")]
    public int Misses { get; set; }
}

public class CacheStatsDto
{
    [JsonPropertyName("db_path")]
    public string DbPath { get; set; } = string.Empty;

    [JsonPropertyName("l1_entries")]
    public int L1Entries { get; set; }

    [JsonPropertyName("l1_bytes")]
    public long L1Bytes { get; set; }

    [JsonPropertyName("l2_entries")]
    public int L2Entries { get; set; }

    [JsonPropertyName("l2_bytes")]
    public long L2Bytes { get; set; }

    [JsonPropertyName("l1_hits")]
    public int L1Hits { get; set; }

    [JsonPropertyName("l2_hits")]
    public int L2Hits { get; set; }

    [JsonPropertyName("misses")]
    public int Misses { get; set; }

    [JsonPropertyName("hit_rate")]
    public double HitRate { get; set; }

    [JsonPropertyName("namespaces")]
    public Dictionary<string, CacheNamespaceStatsDto> Namespaces { get; set; } = new();
}

public class CacheActionResponseDto
{
    [JsonPropertyName("status")]
    public string Status { get; set; } = "ok";

    [JsonPropertyName("cleared_entries")]
    public int ClearedEntries { get; set; }

    [JsonPropertyName("pruned_expired")]
    public int PrunedExpired { get; set; }

    [JsonPropertyName("pruned_evicted")]
    public int PrunedEvicted { get; set; }
}

public class RagModelConfigDto
{
    [JsonPropertyName("status")]
    public string Status { get; set; } = "ok";

    [JsonPropertyName("model")]
    public string Model { get; set; } = string.Empty;

    [JsonPropertyName("embedder_id")]
    public string EmbedderId { get; set; } = string.Empty;

    [JsonPropertyName("dimension")]
    public int Dimension { get; set; }

    [JsonPropertyName("is_custom_model")]
    public bool IsCustomModel { get; set; }

    [JsonPropertyName("reembedded_chunks")]
    public int ReembeddedChunks { get; set; }

    [JsonPropertyName("available_models")]
    public List<string> AvailableModels { get; set; } = new();
}
