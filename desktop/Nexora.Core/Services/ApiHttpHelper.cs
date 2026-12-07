using System;
using System.Collections.Generic;
using System.Net.Http;
using System.Net.Http.Json;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Nexora.Desktop.Models;

namespace Nexora.Desktop.Services;

/// <summary>
/// Shared HTTP/JSON request helpers and API error mapping for NexoraApiClient.
/// </summary>
internal static class ApiHttpHelper
{
    public static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNameCaseInsensitive = true,
    };

    public static async Task EnsureSuccessAsync(HttpResponseMessage response, CancellationToken cancellationToken = default)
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
            statusCode: (int)response.StatusCode);
    }

    public static async Task<T> GetAsync<T>(HttpClient http, string url, CancellationToken cancellationToken = default)
    {
        using var response = await http.GetAsync(url, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<T>(JsonOptions, cancellationToken))!;
    }

    public static async Task<T?> GetOrDefaultAsync<T>(HttpClient http, string url, CancellationToken cancellationToken = default)
    {
        using var response = await http.GetAsync(url, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return await response.Content.ReadFromJsonAsync<T>(JsonOptions, cancellationToken);
    }

    public static async Task<List<T>> GetListAsync<T>(HttpClient http, string url, CancellationToken cancellationToken = default)
        => await GetOrDefaultAsync<List<T>>(http, url, cancellationToken) ?? new List<T>();

    public static async Task<TRes> PostJsonAsync<TReq, TRes>(
        HttpClient http,
        string url,
        TReq payload,
        CancellationToken cancellationToken = default)
    {
        using var response = await http.PostAsJsonAsync(url, payload, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<TRes>(JsonOptions, cancellationToken))!;
    }

    public static async Task<TRes?> PostJsonOrDefaultAsync<TReq, TRes>(
        HttpClient http,
        string url,
        TReq payload,
        CancellationToken cancellationToken = default)
    {
        using var response = await http.PostAsJsonAsync(url, payload, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return await response.Content.ReadFromJsonAsync<TRes>(JsonOptions, cancellationToken);
    }

    public static async Task<bool> PostJsonSuccessAsync<TReq>(
        HttpClient http,
        string url,
        TReq payload,
        CancellationToken cancellationToken = default)
    {
        using var response = await http.PostAsJsonAsync(url, payload, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return response.IsSuccessStatusCode;
    }

    public static async Task<TRes> PostEmptyAsync<TRes>(
        HttpClient http,
        string url,
        CancellationToken cancellationToken = default)
    {
        using var response = await http.PostAsync(url, null, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<TRes>(JsonOptions, cancellationToken))!;
    }

    public static async Task<bool> PostEmptySuccessAsync(
        HttpClient http,
        string url,
        CancellationToken cancellationToken = default)
    {
        using var response = await http.PostAsync(url, null, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return response.IsSuccessStatusCode;
    }

    public static async Task<bool> TryPostEmptyAsync(
        HttpClient http,
        string url,
        CancellationToken cancellationToken = default)
    {
        using var response = await http.PostAsync(url, null, cancellationToken);
        return response.IsSuccessStatusCode;
    }

    public static async Task<TRes> PatchJsonAsync<TReq, TRes>(
        HttpClient http,
        string url,
        TReq payload,
        CancellationToken cancellationToken = default)
    {
        using var response = await http.PatchAsJsonAsync(url, payload, JsonOptions, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return (await response.Content.ReadFromJsonAsync<TRes>(JsonOptions, cancellationToken))!;
    }

    public static async Task<bool> DeleteSuccessAsync(
        HttpClient http,
        string url,
        CancellationToken cancellationToken = default)
    {
        using var response = await http.DeleteAsync(url, cancellationToken);
        await EnsureSuccessAsync(response, cancellationToken);
        return response.IsSuccessStatusCode;
    }

    public static async Task<bool> TryDeleteAsync(
        HttpClient http,
        string url,
        CancellationToken cancellationToken = default)
    {
        using var response = await http.DeleteAsync(url, cancellationToken);
        return response.IsSuccessStatusCode;
    }
}
