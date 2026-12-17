using System;
using System.Collections.ObjectModel;
using System.Threading.Tasks;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Nexora.Desktop.Models;
using Nexora.Desktop.Services;

namespace Nexora.Desktop.ViewModels;

/// <summary>
/// Manages Hybrid RAG knowledge indexing, semantic search, embedding model selection, and L1/L2 cache maintenance.
/// </summary>
public partial class RagAndCacheViewModel : ViewModelBase
{
    private readonly IRagAndCacheApi _apiClient;

    public const string BuiltinRagModelLabel = "Built-in (Fast Offline Hybrid)";

    [ObservableProperty]
    private string _ragStatusSummary = "0 documents · 0 chunks";

    [ObservableProperty]
    private string _ragQueryText = string.Empty;

    [ObservableProperty]
    private string _ragIngestPath = string.Empty;

    [ObservableProperty]
    private string _ragStatusMessage = string.Empty;

    [ObservableProperty]
    private string _cacheStatsSummary = "0% hit rate · 0 L1 · 0 L2";

    [ObservableProperty]
    private CacheStatsDto? _cacheStats;

    [ObservableProperty]
    private string _selectedRagModel = BuiltinRagModelLabel;

    [ObservableProperty]
    private string _customRagModelPath = string.Empty;

    [ObservableProperty]
    private string _activeRagEmbedderLabel = "local-hybrid-hash-v1-384 (384d)";

    public ObservableCollection<RagDocumentDto> RagDocuments { get; } = new();
    public ObservableCollection<RagSearchHitDto> RagHits { get; } = new();
    public ObservableCollection<string> RagModelOptions { get; } = new() { BuiltinRagModelLabel };

    public RagAndCacheViewModel(IRagAndCacheApi apiClient)
    {
        _apiClient = apiClient ?? throw new ArgumentNullException(nameof(apiClient));
    }

    [RelayCommand]
    public Task LoadAllAsync() => LoadKnowledgeAndCacheAsync();

    [RelayCommand]
    public async Task LoadKnowledgeAndCacheAsync()
    {
        try
        {
            var status = await _apiClient.GetRagStatusAsync();
            RagStatusSummary = $"{status.DocumentCount} documents · {status.ChunkCount} chunks ({status.TotalChars:N0} chars)";
            if (!string.IsNullOrWhiteSpace(status.EmbedderId))
            {
                ActiveRagEmbedderLabel = $"{status.EmbedderId} ({status.Dimension}d)";
            }

            var modelCfg = await _apiClient.GetRagModelAsync();
            SyncRagModelOptions(modelCfg);

            var docs = await _apiClient.ListRagDocumentsAsync(limit: 50);
            RagDocuments.ReplaceAll(docs);

            var cstats = await _apiClient.GetCacheStatsAsync();
            CacheStats = cstats;
            var hitPct = Math.Round(cstats.HitRate * 100.0, 1);
            var l2Kb = Math.Round(cstats.L2Bytes / 1024.0, 1);
            CacheStatsSummary = $"{hitPct}% hit rate · L1 {cstats.L1Entries} entries · L2 {cstats.L2Entries} entries ({l2Kb} KB)";
        }
        catch (Exception ex)
        {
            RagStatusMessage = $"Knowledge/Cache status unavailable: {ex.Message}";
        }
    }

    private void SyncRagModelOptions(RagModelConfigDto modelCfg)
    {
        RagModelOptions.Clear();
        RagModelOptions.Add(BuiltinRagModelLabel);
        foreach (var m in modelCfg.AvailableModels)
        {
            if (!RagModelOptions.Contains(m))
            {
                RagModelOptions.Add(m);
            }
        }

        if (!string.IsNullOrWhiteSpace(modelCfg.Model))
        {
            if (!RagModelOptions.Contains(modelCfg.Model))
            {
                RagModelOptions.Add(modelCfg.Model);
            }
            SelectedRagModel = modelCfg.Model;
        }
        else
        {
            SelectedRagModel = BuiltinRagModelLabel;
        }

        if (!string.IsNullOrWhiteSpace(modelCfg.EmbedderId))
        {
            ActiveRagEmbedderLabel = $"{modelCfg.EmbedderId} ({modelCfg.Dimension}d)";
        }
    }

    [RelayCommand]
    public Task IngestRagFileAsync()
    {
        if (string.IsNullOrWhiteSpace(RagIngestPath))
        {
            RagStatusMessage = "Enter a file path to index.";
            return Task.CompletedTask;
        }

        return RunRagActionAsync(
            async () =>
            {
                var res = await _apiClient.IngestRagFileAsync(RagIngestPath.Trim());
                RagStatusMessage = res.SkippedUnchanged
                    ? $"'{res.Title}' is already up to date ({res.ChunkCount} chunks)."
                    : $"Indexed '{res.Title}' ({res.ChunkCount} chunks, {res.TotalChars:N0} chars).";
                await LoadKnowledgeAndCacheAsync();
            },
            ex => $"File ingest failed: {ex.Message}");
    }

    [RelayCommand]
    public Task IngestRagDirectoryAsync()
    {
        if (string.IsNullOrWhiteSpace(RagIngestPath))
        {
            RagStatusMessage = "Enter a directory path to index.";
            return Task.CompletedTask;
        }

        return RunRagActionAsync(
            async () =>
            {
                var res = await _apiClient.IngestRagDirectoryAsync(RagIngestPath.Trim());
                RagStatusMessage = $"Scanned {res.FilesScanned} files: {res.FilesIndexed} indexed, {res.FilesSkippedUnchanged} unchanged ({res.TotalChunks} chunks).";
                await LoadKnowledgeAndCacheAsync();
            },
            ex => $"Directory ingest failed: {ex.Message}");
    }

    [RelayCommand]
    public Task QueryRagAsync()
    {
        if (string.IsNullOrWhiteSpace(RagQueryText))
        {
            RagHits.Clear();
            return Task.CompletedTask;
        }

        return RunRagActionAsync(
            async () =>
            {
                var res = await _apiClient.QueryRagAsync(RagQueryText.Trim(), topK: 8);
                RagHits.ReplaceAll(res.Hits);
                RagStatusMessage = $"Found {res.Count} matching chunk(s){(res.CacheHit ? " (cached)" : "")}.";
            },
            ex => $"RAG query failed: {ex.Message}");
    }

    [RelayCommand]
    public Task DeleteRagDocumentAsync(RagDocumentDto? doc)
    {
        if (doc == null)
        {
            return Task.CompletedTask;
        }

        return RunRagActionAsync(
            async () =>
            {
                if (await _apiClient.DeleteRagDocumentAsync(doc.DocId))
                {
                    RagStatusMessage = $"Removed '{doc.Title}' from RAG index.";
                    await LoadKnowledgeAndCacheAsync();
                }
            },
            ex => $"Failed to remove document: {ex.Message}");
    }

    [RelayCommand]
    public Task ReindexConversationsAsync() => RunRagActionAsync(
        async () =>
        {
            await _apiClient.ReindexConversationsRagAsync();
            RagStatusMessage = "Synced persisted conversations into RAG index.";
            await LoadKnowledgeAndCacheAsync();
        },
        ex => $"Conversation sync failed: {ex.Message}");

    [RelayCommand]
    public Task ClearCacheAsync(string? ns = null) => RunRagActionAsync(
        async () =>
        {
            var res = await _apiClient.ClearCacheAsync(ns);
            RagStatusMessage = $"Cleared {res.ClearedEntries} cache entries.";
            await LoadKnowledgeAndCacheAsync();
        },
        ex => $"Clear cache failed: {ex.Message}");

    [RelayCommand]
    public Task PruneCacheAsync() => RunRagActionAsync(
        async () =>
        {
            var res = await _apiClient.PruneCacheAsync();
            RagStatusMessage = $"Pruned {res.PrunedExpired} expired and {res.PrunedEvicted} evicted cache entries.";
            await LoadKnowledgeAndCacheAsync();
        },
        ex => $"Prune cache failed: {ex.Message}");

    [RelayCommand]
    public Task ApplyRagModelAsync()
    {
        var target = !string.IsNullOrWhiteSpace(CustomRagModelPath)
            ? CustomRagModelPath.Trim()
            : (SelectedRagModel == BuiltinRagModelLabel ? string.Empty : (SelectedRagModel ?? string.Empty).Trim());

        RagStatusMessage = string.IsNullOrEmpty(target)
            ? "Switching to Built-in offline RAG embedder..."
            : $"Loading optional RAG embedding model '{target}'...";

        return RunRagActionAsync(
            async () =>
            {
                var res = await _apiClient.SetRagModelAsync(target, reembedExisting: true);
                ActiveRagEmbedderLabel = $"{res.EmbedderId} ({res.Dimension}d)";
                CustomRagModelPath = string.Empty;
                RagStatusMessage = $"Active RAG embedder: {ActiveRagEmbedderLabel} (re-embedded {res.ReembeddedChunks} chunks).";
                await LoadKnowledgeAndCacheAsync();
            },
            ex => $"Failed switching RAG model: {ex.Message}");
    }

    private Task RunRagActionAsync(Func<Task> action, Func<Exception, string> errorFormatter)
        => RunBusyAsync(
            busyMessage: null,
            action: action,
            errorFormatter: ex => RagStatusMessage = errorFormatter(ex),
            clearError: false,
            propagateToStatus: false);
}
