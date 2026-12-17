using System;
using System.Collections.Generic;
using System.Text.RegularExpressions;

namespace Nexora.Desktop.Services;

public readonly record struct MarkdownInlineRun(string Text, bool IsBold, bool IsCode);

public abstract record MarkdownBlock;
public sealed record MarkdownHeadingBlock(int Level, string Text) : MarkdownBlock;
public sealed record MarkdownCodeBlock(string Language, string Code) : MarkdownBlock;
public sealed record MarkdownHorizontalRuleBlock() : MarkdownBlock;
public sealed record MarkdownTableBlock(IReadOnlyList<IReadOnlyList<string>> Rows) : MarkdownBlock;
public sealed record MarkdownListItemBlock(string Marker, IReadOnlyList<MarkdownInlineRun> Inlines) : MarkdownBlock;
public sealed record MarkdownParagraphBlock(IReadOnlyList<MarkdownInlineRun> Inlines) : MarkdownBlock;

/// <summary>
/// UI-free Markdown block and inline run parser shared by controls and unit tests.
/// </summary>
public static partial class MarkdownBlockParser
{
    [GeneratedRegex(@"(\*\*[^*]+\*\*|`[^`]+`)", RegexOptions.CultureInvariant)]
    private static partial Regex InlineTokenRegex();

    [GeneratedRegex(@"^(\d+)\.\s+(.*)$", RegexOptions.CultureInvariant)]
    private static partial Regex NumberedListRegex();

    public static IReadOnlyList<MarkdownBlock> ParseBlocks(string? markdown)
    {
        if (string.IsNullOrWhiteSpace(markdown))
        {
            return Array.Empty<MarkdownBlock>();
        }

        var lines = markdown.Replace("\r\n", "\n").Split('\n');
        var blocks = new List<MarkdownBlock>();
        var paragraphBuffer = new List<string>();

        void FlushParagraph()
        {
            if (paragraphBuffer.Count == 0)
            {
                return;
            }

            var text = string.Join(" ", paragraphBuffer).Trim();
            paragraphBuffer.Clear();
            if (!string.IsNullOrEmpty(text))
            {
                blocks.Add(new MarkdownParagraphBlock(ParseInlineRuns(text)));
            }
        }

        var i = 0;
        while (i < lines.Length)
        {
            var trimmed = lines[i].Trim();

            if (trimmed.StartsWith("```", StringComparison.Ordinal))
            {
                FlushParagraph();
                var lang = trimmed.Length > 3 ? trimmed[3..].Trim() : string.Empty;
                if (string.IsNullOrEmpty(lang)) lang = "code";
                var codeLines = new List<string>();
                i++;
                while (i < lines.Length && !lines[i].Trim().StartsWith("```", StringComparison.Ordinal))
                {
                    codeLines.Add(lines[i]);
                    i++;
                }
                i++;
                blocks.Add(new MarkdownCodeBlock(lang, string.Join("\n", codeLines)));
                continue;
            }

            if (string.IsNullOrWhiteSpace(trimmed))
            {
                FlushParagraph();
                i++;
                continue;
            }

            if (trimmed.StartsWith('#'))
            {
                FlushParagraph();
                var level = 0;
                while (level < trimmed.Length && trimmed[level] == '#') level++;
                var headingText = StripInlineMarkdown(trimmed[level..].Trim());
                if (!string.IsNullOrEmpty(headingText))
                {
                    blocks.Add(new MarkdownHeadingBlock(level, headingText));
                }
                i++;
                continue;
            }

            if (trimmed is "---" or "***" or "___")
            {
                FlushParagraph();
                blocks.Add(new MarkdownHorizontalRuleBlock());
                i++;
                continue;
            }

            if (trimmed.StartsWith('|') && i + 1 < lines.Length && IsTableSeparator(lines[i + 1]))
            {
                FlushParagraph();
                var tableRows = new List<IReadOnlyList<string>> { ParseTableRow(trimmed) };
                i += 2;
                while (i < lines.Length && lines[i].Trim().StartsWith('|'))
                {
                    tableRows.Add(ParseTableRow(lines[i].Trim()));
                    i++;
                }
                blocks.Add(new MarkdownTableBlock(tableRows));
                continue;
            }

            if (TryParseListItem(trimmed, out var marker, out var itemContent))
            {
                FlushParagraph();
                blocks.Add(new MarkdownListItemBlock(marker, ParseInlineRuns(itemContent)));
                i++;
                continue;
            }

            paragraphBuffer.Add(trimmed);
            i++;
        }

        FlushParagraph();
        return blocks;
    }

    public static IReadOnlyList<MarkdownInlineRun> ParseInlineRuns(string text)
    {
        if (string.IsNullOrEmpty(text))
        {
            return Array.Empty<MarkdownInlineRun>();
        }

        var runs = new List<MarkdownInlineRun>();
        var tokens = InlineTokenRegex().Split(text);
        foreach (var token in tokens)
        {
            if (string.IsNullOrEmpty(token))
            {
                continue;
            }

            if (token.StartsWith("**", StringComparison.Ordinal) && token.EndsWith("**", StringComparison.Ordinal) && token.Length > 4)
            {
                runs.Add(new MarkdownInlineRun(token[2..^2], IsBold: true, IsCode: false));
            }
            else if (token.StartsWith('`') && token.EndsWith('`') && token.Length > 2)
            {
                runs.Add(new MarkdownInlineRun(token[1..^1], IsBold: false, IsCode: true));
            }
            else
            {
                runs.Add(new MarkdownInlineRun(token, IsBold: false, IsCode: false));
            }
        }

        return runs;
    }

    public static string StripInlineMarkdown(string input)
        => string.IsNullOrEmpty(input)
            ? string.Empty
            : input.Replace("**", string.Empty).Replace("`", string.Empty);

    private static bool IsTableSeparator(string line)
    {
        var t = line.Trim();
        return t.StartsWith('|') && t.Contains("---", StringComparison.Ordinal);
    }

    private static string[] ParseTableRow(string line)
    {
        var cells = line.Trim('|').Split('|');
        for (var c = 0; c < cells.Length; c++)
        {
            cells[c] = StripInlineMarkdown(cells[c].Trim());
        }
        return cells;
    }

    private static bool TryParseListItem(string trimmed, out string marker, out string content)
    {
        if (trimmed.StartsWith("- ", StringComparison.Ordinal) || trimmed.StartsWith("* ", StringComparison.Ordinal))
        {
            marker = "•";
            content = trimmed[2..].Trim();
            return true;
        }

        var numMatch = NumberedListRegex().Match(trimmed);
        if (numMatch.Success)
        {
            marker = $"{numMatch.Groups[1].Value}.";
            content = numMatch.Groups[2].Value.Trim();
            return true;
        }

        marker = string.Empty;
        content = string.Empty;
        return false;
    }
}
