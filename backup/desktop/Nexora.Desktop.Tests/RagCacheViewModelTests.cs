using System;
using System.Collections.Generic;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Moq;
using Nexora.Desktop.Models;
using Nexora.Desktop.Services;
using Nexora.Desktop.ViewModels;
using Xunit;

namespace Nexora.Desktop.Tests;

public class RagCacheViewModelTests
{
    private sealed class StubHttpHandler : HttpMessageHandler
    {
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            var path = request.RequestUri?.AbsolutePath ?? "";
            object payload = path switch
            {
                "/api/rag/status" => new RagStatusDto { DocumentCount = 3, ChunkCount = 22, TotalChars = 15000 },
                "/api/rag/model" => new RagModelConfigDto
                {
                    Model = "nomic-embed-text.gguf",
                    EmbedderId = "llamacpp:nomic-embed-text.gguf",
                    Dimension = 768,
                    IsCustomModel = true,
                    AvailableModels = new List<string> { "nomic-embed-text.gguf" }
                },
                "/api/rag/documents" => new[] { new RagDocumentDto { DocId = "d1", Title = "notes.md", SourceType = "file", ChunkCount = 4 } },
                "/api/rag/query" => new RagQueryResponseDto { Query = "test", Count = 1, CacheHit = true },
                "/api/cache/stats" => new CacheStatsDto { L1Entries = 2, L2Entries = 8, HitRate = 0.5 },
                "/api/cache/clear" => new CacheActionResponseDto { ClearedEntries = 8 },
                _ => new { status = "ok" }
            };
            var json = JsonSerializer.Serialize(payload);
            return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK)
            {
                Content = new StringContent(json, Encoding.UTF8, "application/json")
            });
        }
    }

    [Fact]
    public async Task RagAndCacheViewModel_LoadsQueriesIngestsAndClearsRagAndCache()
    {
        var mockClient = new Mock<INexoraApiClient>();
        mockClient.Setup(c => c.GetRagStatusAsync(It.IsAny<CancellationToken>()))
            .ReturnsAsync(new RagStatusDto { DocumentCount = 2, ChunkCount = 14, TotalChars = 12000 });
        mockClient.Setup(c => c.ListRagDocumentsAsync(It.IsAny<string?>(), It.IsAny<string?>(), It.IsAny<int>(), It.IsAny<CancellationToken>()))
            .ReturnsAsync(new[]
            {
                new RagDocumentDto { DocId = "doc_1", SourceType = "file", SourceId = "C:\\logs\\app.log", Title = "app.log", ChunkCount = 10 }
            });
        mockClient.Setup(c => c.IngestRagFileAsync("C:\\docs\\manual.md", false, It.IsAny<CancellationToken>()))
            .ReturnsAsync(new RagIngestResultDto { DocId = "doc_2", Title = "manual.md", ChunkCount = 5, TotalChars = 4200 });
        mockClient.Setup(c => c.IngestRagDirectoryAsync("C:\\docs\\manual.md", "*", true, false, It.IsAny<CancellationToken>()))
            .ReturnsAsync(new RagDirectoryIngestResultDto { Directory = "C:\\docs\\manual.md", FilesScanned = 4, FilesIndexed = 3, TotalChunks = 18 });
        mockClient.Setup(c => c.QueryRagAsync("launch_dev", 8, null, It.IsAny<CancellationToken>()))
            .ReturnsAsync(new RagQueryResponseDto
            {
                Query = "launch_dev",
                Count = 1,
                CacheHit = true,
                Hits = new List<RagSearchHitDto>
                {
                    new() { ChunkId = "c1", SourceType = "file", Title = "manual.md", SectionTitle = "Setup", Text = "Use launch_dev.bat" }
                }
            });
        mockClient.Setup(c => c.DeleteRagDocumentAsync("doc_1", It.IsAny<CancellationToken>())).ReturnsAsync(true);
        mockClient.Setup(c => c.ReindexConversationsRagAsync(It.IsAny<CancellationToken>())).ReturnsAsync(true);
        mockClient.Setup(c => c.GetCacheStatsAsync(It.IsAny<CancellationToken>()))
            .ReturnsAsync(new CacheStatsDto { L1Entries = 4, L2Entries = 12, L2Bytes = 4096, HitRate = 0.75 });
        mockClient.Setup(c => c.PruneCacheAsync(It.IsAny<CancellationToken>()))
            .ReturnsAsync(new CacheActionResponseDto { PrunedExpired = 2 });
        mockClient.Setup(c => c.ClearCacheAsync(It.IsAny<string?>(), It.IsAny<CancellationToken>()))
            .ReturnsAsync(new CacheActionResponseDto { ClearedEntries = 12 });
        var activeRagModel = "";
        var activeEmbedderId = "local-hybrid-hash-v1-384";
        var activeDim = 384;
        mockClient.Setup(c => c.GetRagModelAsync(It.IsAny<CancellationToken>()))
            .ReturnsAsync(() => new RagModelConfigDto
            {
                Model = activeRagModel,
                EmbedderId = activeEmbedderId,
                Dimension = activeDim,
                IsCustomModel = !string.IsNullOrEmpty(activeRagModel),
                AvailableModels = new List<string> { "nomic-embed-text.gguf" }
            });
        mockClient.Setup(c => c.SetRagModelAsync("nomic-embed-text.gguf", true, It.IsAny<CancellationToken>()))
            .ReturnsAsync(() =>
            {
                activeRagModel = "nomic-embed-text.gguf";
                activeEmbedderId = "llamacpp:nomic-embed-text.gguf";
                activeDim = 768;
                return new RagModelConfigDto
                {
                    Model = activeRagModel,
                    EmbedderId = activeEmbedderId,
                    Dimension = activeDim,
                    IsCustomModel = true,
                    ReembeddedChunks = 14,
                    AvailableModels = new List<string> { "nomic-embed-text.gguf" }
                };
            });

        var vm = new RagAndCacheViewModel(mockClient.Object);

        await vm.LoadKnowledgeAndCacheAsync();
        Assert.Contains("2 documents", vm.RagStatusSummary);
        Assert.Contains("75%", vm.CacheStatsSummary);
        Assert.Single(vm.RagDocuments);

        vm.RagIngestPath = "C:\\docs\\manual.md";
        await vm.IngestRagFileAsync();
        Assert.Contains("manual.md", vm.RagStatusMessage);

        await vm.IngestRagDirectoryAsync();
        Assert.Contains("3 indexed", vm.RagStatusMessage);

        vm.RagQueryText = "launch_dev";
        await vm.QueryRagAsync();
        Assert.Single(vm.RagHits);
        Assert.Contains("cached", vm.RagStatusMessage);

        await vm.DeleteRagDocumentAsync(vm.RagDocuments[0]);
        mockClient.Verify(c => c.DeleteRagDocumentAsync("doc_1", It.IsAny<CancellationToken>()), Times.Once);

        await vm.ReindexConversationsAsync();
        mockClient.Verify(c => c.ReindexConversationsRagAsync(It.IsAny<CancellationToken>()), Times.Once);

        await vm.PruneCacheAsync();
        mockClient.Verify(c => c.PruneCacheAsync(It.IsAny<CancellationToken>()), Times.Once);

        await vm.ClearCacheAsync(null);
        mockClient.Verify(c => c.ClearCacheAsync(null, It.IsAny<CancellationToken>()), Times.Once);

        Assert.Contains("nomic-embed-text.gguf", vm.RagModelOptions);
        vm.SelectedRagModel = "nomic-embed-text.gguf";
        await vm.ApplyRagModelAsync();
        mockClient.Verify(c => c.SetRagModelAsync("nomic-embed-text.gguf", true, It.IsAny<CancellationToken>()), Times.Once);
        Assert.Contains("768d", vm.ActiveRagEmbedderLabel);
    }

    [Fact]
    public async Task NexoraApiClient_DeserializesRagAndCacheEndpoints()
    {
        using var http = new HttpClient(new StubHttpHandler()) { BaseAddress = new Uri("http://127.0.0.1:8000") };
        var client = new NexoraApiClient(http);

        var status = await client.GetRagStatusAsync();
        Assert.Equal(3, status.DocumentCount);

        var modelCfg = await client.GetRagModelAsync();
        Assert.True(modelCfg.IsCustomModel);
        Assert.Equal(768, modelCfg.Dimension);

        var setModel = await client.SetRagModelAsync("nomic-embed-text.gguf");
        Assert.Equal("llamacpp:nomic-embed-text.gguf", setModel.EmbedderId);

        var docs = await client.ListRagDocumentsAsync();
        Assert.Single(docs);

        var q = await client.QueryRagAsync("test");
        Assert.True(q.CacheHit);

        var cstats = await client.GetCacheStatsAsync();
        Assert.Equal(8, cstats.L2Entries);

        var cleared = await client.ClearCacheAsync();
        Assert.Equal(8, cleared.ClearedEntries);
    }
}
