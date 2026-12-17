using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using System.Text.Json;

namespace Nexora.Desktop.Models;

public readonly record struct ThinkingParseResult(string Thinking, string Answer, bool IsThinkingActive);

/// <summary>
/// Extracts &lt;think&gt;...&lt;/think&gt; reasoning blocks and linked work-item thinking metadata from message text.
/// </summary>
public static class ThinkingBlockParser
{
    private const string OpenTag = "<think>";
    private const string CloseTag = "</think>";

    public static ThinkingParseResult Parse(string? rawContent, ConversationWorkItem? linkedWorkItem = null)
    {
        var raw = rawContent ?? string.Empty;
        var thinkingParts = new List<string>();
        var answerBuilder = new StringBuilder();
        var isThinkingActive = false;

        if (!string.IsNullOrEmpty(raw))
        {
            var firstOpen = raw.IndexOf(OpenTag, StringComparison.OrdinalIgnoreCase);
            var firstClose = raw.IndexOf(CloseTag, StringComparison.OrdinalIgnoreCase);

            // Chat templates can pre-fill <think> in the prompt so model output starts inside thinking and emits </think>.
            if (firstClose >= 0 && (firstOpen < 0 || firstClose < firstOpen))
            {
                var pre = raw[..firstClose].Trim();
                if (!string.IsNullOrEmpty(pre))
                {
                    thinkingParts.Add(pre);
                }
                raw = raw[(firstClose + CloseTag.Length)..];
            }

            var idx = 0;
            while (idx < raw.Length)
            {
                var openIdx = raw.IndexOf(OpenTag, idx, StringComparison.OrdinalIgnoreCase);
                if (openIdx < 0)
                {
                    answerBuilder.Append(raw[idx..]);
                    break;
                }

                if (openIdx > idx)
                {
                    answerBuilder.Append(raw[idx..openIdx]);
                }

                var contentStart = openIdx + OpenTag.Length;
                var closeIdx = raw.IndexOf(CloseTag, contentStart, StringComparison.OrdinalIgnoreCase);
                if (closeIdx < 0)
                {
                    var partial = raw[contentStart..].Trim();
                    if (!string.IsNullOrEmpty(partial))
                    {
                        thinkingParts.Add(partial);
                    }
                    isThinkingActive = true;
                    break;
                }

                var block = raw[contentStart..closeIdx].Trim();
                if (!string.IsNullOrEmpty(block))
                {
                    thinkingParts.Add(block);
                }
                idx = closeIdx + CloseTag.Length;
            }
        }

        AppendWorkItemThinking(linkedWorkItem, thinkingParts);

        var thinking = string.Join("\n\n", thinkingParts.Where(p => !string.IsNullOrWhiteSpace(p))).Trim();
        var answer = answerBuilder.ToString().Trim();
        if (answer == "..." && !string.IsNullOrEmpty(thinking))
        {
            answer = string.Empty;
        }

        return new ThinkingParseResult(thinking, answer, isThinkingActive);
    }

    private static void AppendWorkItemThinking(ConversationWorkItem? workItem, List<string> thinkingParts)
    {
        if (workItem == null)
        {
            return;
        }

        var liveThought = ExtractWorkLiveThinking(workItem);
        if (!string.IsNullOrWhiteSpace(liveThought))
        {
            thinkingParts.Add(liveThought);
        }

        var workSteps = ExtractWorkThinkingSteps(workItem);
        if (workSteps.Count > 0)
        {
            thinkingParts.Add(string.Join("\n", workSteps));
        }
        else if (workItem.IsInProgress && !string.IsNullOrWhiteSpace(workItem.ProgressLabel))
        {
            thinkingParts.Add($"• {workItem.ProgressLabel}");
        }
    }

    private static string ExtractWorkLiveThinking(ConversationWorkItem workItem)
    {
        if (workItem.Routing != null && workItem.Routing.TryGetValue("live_thinking", out var raw) && raw != null)
        {
            if (raw is JsonElement el && el.ValueKind == JsonValueKind.String)
            {
                return el.GetString()?.Trim() ?? string.Empty;
            }
            return raw.ToString()?.Trim() ?? string.Empty;
        }
        return string.Empty;
    }

    private static List<string> ExtractWorkThinkingSteps(ConversationWorkItem workItem)
    {
        var steps = new List<string>();
        if (workItem.Routing == null || !workItem.Routing.TryGetValue("thinking_log", out var rawLog) || rawLog == null)
        {
            return steps;
        }

        if (rawLog is JsonElement el && el.ValueKind == JsonValueKind.Array)
        {
            foreach (var item in el.EnumerateArray())
            {
                var s = item.GetString()?.Trim();
                if (!string.IsNullOrWhiteSpace(s))
                {
                    steps.Add(s);
                }
            }
        }
        else if (rawLog is IEnumerable<object> enumerable)
        {
            foreach (var obj in enumerable)
            {
                var s = obj?.ToString()?.Trim();
                if (!string.IsNullOrWhiteSpace(s))
                {
                    steps.Add(s);
                }
            }
        }

        return steps;
    }
}
