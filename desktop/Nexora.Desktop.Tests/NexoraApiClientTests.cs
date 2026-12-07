using System;
using System.Net;
using System.Net.Http;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Nexora.Desktop.Models;
using Nexora.Desktop.Services;
using Xunit;
using TaskStatus = Nexora.Desktop.Models.TaskStatus;

namespace Nexora.Desktop.Tests;

public class NexoraApiClientTests
{
    private sealed class MockHttpMessageHandler : HttpMessageHandler
    {
        private readonly Func<HttpRequestMessage, HttpResponseMessage> _handler;

        public MockHttpMessageHandler(Func<HttpRequestMessage, HttpResponseMessage> handler)
        {
            _handler = handler;
        }

        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
            => Task.FromResult(_handler(request));
    }

    [Fact]
    public async Task GetHealthAsync_ReturnsParsedHealth()
    {
        using var handler = new MockHttpMessageHandler(req =>
        {
            Assert.Equal(HttpMethod.Get, req.Method);
            Assert.Equal("/api/health", req.RequestUri?.AbsolutePath);
            return new HttpResponseMessage(HttpStatusCode.OK)
            {
                Content = new StringContent("{\"status\":\"ok\",\"app_name\":\"NEXORA\",\"version\":\"0.1.0\",\"environment\":\"test\"}")
            };
        });

        using var http = new HttpClient(handler);
        var client = new NexoraApiClient(http);
        var health = await client.GetHealthAsync();

        Assert.Equal("ok", health.Status);
        Assert.Equal("0.1.0", health.Version);
        Assert.Equal("NEXORA", health.AppName);
    }

    [Fact]
    public async Task CreateTaskAsync_SendsRequestAndReturnsTask()
    {
        using var handler = new MockHttpMessageHandler(req =>
        {
            Assert.Equal(HttpMethod.Post, req.Method);
            Assert.Equal("/api/agent/tasks", req.RequestUri?.AbsolutePath);

            var responseJson = JsonSerializer.Serialize(new TaskResponse(
                Task: new AgentTask(
                    TaskId: "task_123",
                    Prompt: "Build app",
                    Status: TaskStatus.SUBMITTED)));

            return new HttpResponseMessage(HttpStatusCode.Created)
            {
                Content = new StringContent(responseJson)
            };
        });

        using var http = new HttpClient(handler);
        var client = new NexoraApiClient(http);
        var task = await client.CreateTaskAsync("Build app", "coding-planner");

        Assert.Equal("task_123", task.TaskId);
        Assert.Equal("Build app", task.Prompt);
        Assert.Equal(TaskStatus.SUBMITTED, task.Status);
    }

    [Fact]
    public async Task ListTasksAsync_ParsesBackendArrayResponse()
    {
        using var handler = new MockHttpMessageHandler(req =>
        {
            Assert.Equal(HttpMethod.Get, req.Method);
            Assert.Equal("/api/agent/tasks", req.RequestUri?.AbsolutePath);
            return new HttpResponseMessage(HttpStatusCode.OK)
            {
                Content = new StringContent("[{\"task_id\":\"task_123\",\"prompt\":\"Build app\",\"status\":\"SUBMITTED\"}]")
            };
        });

        using var http = new HttpClient(handler);
        var client = new NexoraApiClient(http);
        var tasks = await client.ListTasksAsync();

        var task = Assert.Single(tasks);
        Assert.Equal("task_123", task.TaskId);
    }

    [Fact]
    public async Task DecideApprovalAsync_SendsExactApprovalPayload()
    {
        using var handler = new MockHttpMessageHandler(req =>
        {
            Assert.Equal(HttpMethod.Post, req.Method);
            Assert.Equal("/api/agent/tasks/task_abc/approve", req.RequestUri?.AbsolutePath);

            var responseJson = JsonSerializer.Serialize(new TaskResponse(
                Task: new AgentTask(
                    TaskId: "task_abc",
                    Prompt: "Delete temp file",
                    Status: TaskStatus.EXECUTING)));

            return new HttpResponseMessage(HttpStatusCode.OK)
            {
                Content = new StringContent(responseJson)
            };
        });

        using var http = new HttpClient(handler);
        var client = new NexoraApiClient(http);
        var updated = await client.DecideApprovalAsync("task_abc", "appr_999", approved: true);

        Assert.Equal("task_abc", updated.TaskId);
        Assert.Equal(TaskStatus.EXECUTING, updated.Status);
    }

    [Fact]
    public async Task ApiError_ThrowsNexoraApiException()
    {
        using var handler = new MockHttpMessageHandler(_ => new HttpResponseMessage(HttpStatusCode.NotFound)
        {
            Content = new StringContent("{\"error\":{\"code\":\"MODEL_NOT_FOUND\",\"message\":\"Model not found\",\"details\":null}}")
        });

        using var http = new HttpClient(handler);
        var client = new NexoraApiClient(http);
        var ex = await Assert.ThrowsAsync<NexoraApiException>(() => client.GetTaskAsync("task_missing"));

        Assert.Equal("MODEL_NOT_FOUND", ex.Code);
        Assert.Equal("Model not found", ex.Message);
        Assert.Equal(404, ex.StatusCode);
    }

    [Fact]
    public async Task SetActiveModelAsync_SendsRequest()
    {
        using var handler = new MockHttpMessageHandler(req =>
        {
            Assert.Equal(HttpMethod.Post, req.Method);
            Assert.Equal("/api/models/active", req.RequestUri?.AbsolutePath);
            return new HttpResponseMessage(HttpStatusCode.OK)
            {
                Content = new StringContent("{\"status\":\"ok\",\"active_model\":\"mistral-7b.gguf\"}")
            };
        });

        using var http = new HttpClient(handler);
        var client = new NexoraApiClient(http);
        Assert.True(await client.SetActiveModelAsync("mistral-7b.gguf"));
    }

    [Fact]
    public async Task GetModelsStatusAsync_ParsesLocalModelStatus()
    {
        using var handler = new MockHttpMessageHandler(req =>
        {
            Assert.Equal(HttpMethod.Get, req.Method);
            Assert.Equal("/api/models/status", req.RequestUri?.AbsolutePath);
            return new HttpResponseMessage(HttpStatusCode.OK)
            {
                Content = new StringContent("{\"ready\":true,\"model_available\":true,\"active_model\":\"model.gguf\",\"models_dir\":\"data/models\",\"accel_backend\":\"gpu\",\"installed_models\":[\"model.gguf\"]}")
            };
        });

        using var http = new HttpClient(handler);
        var client = new NexoraApiClient(http);
        var status = await client.GetModelsStatusAsync();

        Assert.True(status.Ready);
        Assert.True(status.ModelAvailable);
        Assert.Equal("model.gguf", status.ActiveModel);
        Assert.Equal("gpu", status.AccelBackend);
    }

    [Fact]
    public async Task TriggerEmergencyStopAsync_PostsReasonAndReturnsTrue()
    {
        string? capturedBody = null;
        using var handler = new MockHttpMessageHandler(req =>
        {
            Assert.Equal(HttpMethod.Post, req.Method);
            Assert.Equal("/api/desktop/emergency-stop", req.RequestUri?.AbsolutePath);
            capturedBody = req.Content?.ReadAsStringAsync().GetAwaiter().GetResult();
            return new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent("{\"stopped\":true}") };
        });

        using var http = new HttpClient(handler);
        var client = new NexoraApiClient(http);
        Assert.True(await client.TriggerEmergencyStopAsync("Operator stop"));
        Assert.Contains("Operator stop", capturedBody);
    }

    [Fact]
    public async Task DeleteMcpServerAsync_ReturnsFalseOnNotFound()
    {
        using var handler = new MockHttpMessageHandler(req =>
        {
            Assert.Equal(HttpMethod.Delete, req.Method);
            Assert.Equal("/api/mcp/servers/missing", req.RequestUri?.AbsolutePath);
            return new HttpResponseMessage(HttpStatusCode.NotFound);
        });

        using var http = new HttpClient(handler);
        var client = new NexoraApiClient(http);
        Assert.False(await client.DeleteMcpServerAsync("missing"));
    }

    [Fact]
    public void SnakeCaseEnumConverter_RoundTripsConversationEnums()
    {
        var req = new ConversationMessageRequest("hello", ChatMode.AnswerOnly, null);
        var json = JsonSerializer.Serialize(req);
        Assert.Contains("\"mode\":\"answer_only\"", json);

        var parsedMode = JsonSerializer.Deserialize<ChatMode>("\"desktop_vision\"");
        Assert.Equal(ChatMode.DesktopVision, parsedMode);

        var parsedIntent = JsonSerializer.Deserialize<WorkItemIntent>("\"mcp_onboard\"");
        Assert.Equal(WorkItemIntent.McpOnboard, parsedIntent);

        var parsedStatus = JsonSerializer.Deserialize<WorkItemStatus>("\"awaiting_confirmation\"");
        Assert.Equal(WorkItemStatus.AwaitingConfirmation, parsedStatus);

        var parsedAuth = JsonSerializer.Deserialize<AuthorizationState>("\"approval_pending\"");
        Assert.Equal(AuthorizationState.ApprovalPending, parsedAuth);
    }
}
