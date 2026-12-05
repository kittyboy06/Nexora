using System;
using System.Collections.Generic;
using System.Text.RegularExpressions;
using Microsoft.UI;
using Microsoft.UI.Text;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Documents;
using Microsoft.UI.Xaml.Media;
using Windows.ApplicationModel.DataTransfer;
using Windows.UI.Text;

namespace Nexora.Desktop.Controls;

public sealed partial class MarkdownMessageControl : UserControl
{
    public static readonly DependencyProperty MarkdownTextProperty =
        DependencyProperty.Register(
            nameof(MarkdownText),
            typeof(string),
            typeof(MarkdownMessageControl),
            new PropertyMetadata(string.Empty, OnMarkdownTextChanged));

    public string MarkdownText
    {
        get => (string)GetValue(MarkdownTextProperty);
        set => SetValue(MarkdownTextProperty, value);
    }

    private string? _lastRenderedMarkdown;
    private ElementTheme? _lastRenderedTheme;

    public MarkdownMessageControl()
    {
        this.InitializeComponent();
        this.ActualThemeChanged += (_, _) => RenderMarkdown(MarkdownText, force: true);
        this.Loaded += (_, _) => RenderMarkdown(MarkdownText, force: false);
    }

    private static void OnMarkdownTextChanged(DependencyObject d, DependencyPropertyChangedEventArgs e)
    {
        if (d is MarkdownMessageControl ctrl)
        {
            ctrl.RenderMarkdown(e.NewValue as string ?? string.Empty, force: false);
        }
    }

    private Brush ResolveBrush(string key, Windows.UI.Color fallback)
    {
        try
        {
            var resDict = Application.Current?.Resources;
            if (resDict != null)
            {
                var themeKey = this.ActualTheme == ElementTheme.Dark ? "Dark" : "Light";
                foreach (var merged in resDict.MergedDictionaries)
                {
                    if (merged.ThemeDictionaries.TryGetValue(themeKey, out var themeObj)
                        && themeObj is ResourceDictionary themeDict
                        && themeDict.TryGetValue(key, out var themedVal)
                        && themedVal is Brush themedBrush)
                    {
                        return themedBrush;
                    }
                }
                if (resDict.TryGetValue(key, out var val) && val is Brush b)
                {
                    return b;
                }
            }
        }
        catch
        {
            // Fallback below
        }
        return new SolidColorBrush(fallback);
    }

    private static FontFamily ResolveFont(string key, string fallback)
    {
        if (Application.Current?.Resources != null && Application.Current.Resources.TryGetValue(key, out var val) && val is FontFamily f)
        {
            return f;
        }
        return new FontFamily(fallback);
    }

    private void RenderMarkdown(string markdown, bool force = false)
    {
        var currentTheme = this.ActualTheme;
        if (!force && _lastRenderedTheme == currentTheme && string.Equals(_lastRenderedMarkdown, markdown, StringComparison.Ordinal))
        {
            return;
        }
        _lastRenderedMarkdown = markdown;
        _lastRenderedTheme = currentTheme;

        BlocksPanel.Children.Clear();
        if (string.IsNullOrWhiteSpace(markdown))
        {
            return;
        }

        var lines = markdown.Replace("\r\n", "\n").Split('\n');
        var displayFont = ResolveFont("FontFamilyDisplay", "Segoe UI Variable");
        var uiFont = ResolveFont("FontFamilyUi", "Segoe UI Variable");
        var codeFont = ResolveFont("FontFamilyCode", "Consolas");
        var isDark = this.ActualTheme == ElementTheme.Dark;
        var textPrimary = ResolveBrush("TextPrimaryBrush", isDark
            ? Windows.UI.Color.FromArgb(255, 245, 238, 220)
            : Windows.UI.Color.FromArgb(255, 23, 23, 23));
        var textSecondary = ResolveBrush("TextSecondaryBrush", isDark
            ? Windows.UI.Color.FromArgb(255, 184, 178, 167)
            : Windows.UI.Color.FromArgb(255, 98, 95, 88));
        var borderBrush = ResolveBrush("BorderBrush", isDark
            ? Windows.UI.Color.FromArgb(255, 230, 223, 206)
            : Windows.UI.Color.FromArgb(255, 23, 23, 23));
        var surfaceSecondary = ResolveBrush("SurfaceSecondaryBrush", isDark
            ? Windows.UI.Color.FromArgb(255, 48, 48, 48)
            : Windows.UI.Color.FromArgb(255, 239, 231, 213));

        var i = 0;
        var paragraphBuffer = new List<string>();

        void FlushParagraph()
        {
            if (paragraphBuffer.Count == 0) return;
            var text = string.Join(" ", paragraphBuffer).Trim();
            paragraphBuffer.Clear();
            if (!string.IsNullOrEmpty(text))
            {
                BlocksPanel.Children.Add(BuildRichTextBlock(text, uiFont, codeFont, textPrimary, 14));
            }
        }

        while (i < lines.Length)
        {
            var line = lines[i];
            var trimmed = line.Trim();

            // 1. Fenced code block
            if (trimmed.StartsWith("```", StringComparison.Ordinal))
            {
                FlushParagraph();
                var lang = trimmed.Length > 3 ? trimmed[3..].Trim() : "code";
                if (string.IsNullOrEmpty(lang)) lang = "code";
                var codeLines = new List<string>();
                i++;
                while (i < lines.Length && !lines[i].Trim().StartsWith("```", StringComparison.Ordinal))
                {
                    codeLines.Add(lines[i]);
                    i++;
                }
                i++; // skip closing fence
                BlocksPanel.Children.Add(BuildCodeBlock(string.Join("\n", codeLines), lang, codeFont, borderBrush));
                continue;
            }

            // 2. Blank line
            if (string.IsNullOrWhiteSpace(trimmed))
            {
                FlushParagraph();
                i++;
                continue;
            }

            // 3. Heading
            if (trimmed.StartsWith('#'))
            {
                FlushParagraph();
                var level = 0;
                while (level < trimmed.Length && trimmed[level] == '#') level++;
                var headingText = trimmed[level..].Trim();
                if (!string.IsNullOrEmpty(headingText))
                {
                    var size = level switch
                    {
                        1 => 20.0,
                        2 => 17.0,
                        3 => 15.0,
                        _ => 14.0
                    };
                    var tb = new TextBlock
                    {
                        Text = StripInlineMarkdown(headingText),
                        FontFamily = displayFont,
                        FontWeight = FontWeights.Bold,
                        FontSize = size,
                        Foreground = textPrimary,
                        TextWrapping = TextWrapping.Wrap,
                        IsTextSelectionEnabled = true,
                        Margin = new Thickness(0, 6, 0, 2)
                    };
                    BlocksPanel.Children.Add(tb);
                }
                i++;
                continue;
            }

            // 4. Horizontal rule
            if (trimmed is "---" or "***" or "___")
            {
                FlushParagraph();
                BlocksPanel.Children.Add(new Border
                {
                    Height = 2,
                    Background = borderBrush,
                    Margin = new Thickness(0, 4, 0, 4)
                });
                i++;
                continue;
            }

            // 5. Markdown Table
            if (trimmed.StartsWith('|') && i + 1 < lines.Length && IsTableSeparator(lines[i + 1]))
            {
                FlushParagraph();
                var tableLines = new List<string> { trimmed };
                i += 2; // skip separator
                while (i < lines.Length && lines[i].Trim().StartsWith('|'))
                {
                    tableLines.Add(lines[i].Trim());
                    i++;
                }
                BlocksPanel.Children.Add(BuildTable(tableLines, displayFont, uiFont, textPrimary, borderBrush, surfaceSecondary));
                continue;
            }

            // 6. Bullet or numbered list item
            if (IsListItem(trimmed, out var marker, out var itemContent))
            {
                FlushParagraph();
                var row = new Grid { ColumnSpacing = 8, Margin = new Thickness(4, 1, 0, 1) };
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

                var markerTb = new TextBlock
                {
                    Text = marker,
                    FontFamily = codeFont,
                    FontWeight = FontWeights.SemiBold,
                    FontSize = 13,
                    Foreground = textSecondary,
                    VerticalAlignment = VerticalAlignment.Top,
                    Margin = new Thickness(0, 1, 0, 0)
                };
                Grid.SetColumn(markerTb, 0);
                row.Children.Add(markerTb);

                var contentBlock = BuildRichTextBlock(itemContent, uiFont, codeFont, textPrimary, 14);
                Grid.SetColumn(contentBlock, 1);
                row.Children.Add(contentBlock);

                BlocksPanel.Children.Add(row);
                i++;
                continue;
            }

            // 7. Regular paragraph line
            paragraphBuffer.Add(trimmed);
            i++;
        }

        FlushParagraph();
    }

    private static bool IsTableSeparator(string line)
    {
        var t = line.Trim();
        return t.StartsWith('|') && t.Contains("---", StringComparison.Ordinal);
    }

    private static bool IsListItem(string trimmed, out string marker, out string content)
    {
        if (trimmed.StartsWith("- ", StringComparison.Ordinal) || trimmed.StartsWith("* ", StringComparison.Ordinal))
        {
            marker = "•";
            content = trimmed[2..].Trim();
            return true;
        }
        var numMatch = Regex.Match(trimmed, @"^(\d+)\.\s+(.*)$");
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

    private static string StripInlineMarkdown(string input)
        => input.Replace("**", string.Empty).Replace("`", string.Empty);

    private static RichTextBlock BuildRichTextBlock(
        string text,
        FontFamily uiFont,
        FontFamily codeFont,
        Brush textPrimary,
        double fontSize)
    {
        var rtb = new RichTextBlock
        {
            FontFamily = uiFont,
            FontSize = fontSize,
            LineHeight = 22,
            Foreground = textPrimary,
            TextWrapping = TextWrapping.Wrap,
            IsTextSelectionEnabled = true
        };

        var paragraph = new Paragraph();
        var tokens = Regex.Split(text, @"(\*\*[^*]+\*\*|`[^`]+`)");
        foreach (var token in tokens)
        {
            if (string.IsNullOrEmpty(token)) continue;

            if (token.StartsWith("**", StringComparison.Ordinal) && token.EndsWith("**", StringComparison.Ordinal) && token.Length > 4)
            {
                paragraph.Inlines.Add(new Run
                {
                    Text = token[2..^2],
                    FontWeight = FontWeights.Bold
                });
            }
            else if (token.StartsWith('`') && token.EndsWith('`') && token.Length > 2)
            {
                paragraph.Inlines.Add(new Run
                {
                    Text = token[1..^1],
                    FontFamily = codeFont,
                    FontWeight = FontWeights.Medium
                });
            }
            else
            {
                paragraph.Inlines.Add(new Run { Text = token });
            }
        }

        rtb.Blocks.Add(paragraph);
        return rtb;
    }

    private Border BuildCodeBlock(string code, string lang, FontFamily codeFont, Brush borderBrush)
    {
        var bg = ResolveBrush("CodeBlockBgBrush", Windows.UI.Color.FromArgb(255, 25, 25, 25));
        var fg = ResolveBrush("CodeBlockTextBrush", Windows.UI.Color.FromArgb(255, 245, 238, 220));
        var yellow = ResolveBrush("HighlightYellowBrush", Windows.UI.Color.FromArgb(255, 255, 206, 50));
        var ink = ResolveBrush("InkBlackBrush", Windows.UI.Color.FromArgb(255, 23, 23, 23));

        var container = new Border
        {
            Background = bg,
            BorderBrush = borderBrush,
            BorderThickness = new Thickness(2),
            CornerRadius = new CornerRadius(12),
            Margin = new Thickness(0, 4, 0, 4)
        };

        var stack = new StackPanel();

        // Code block header bar
        var header = new Border
        {
            BorderBrush = new SolidColorBrush(Windows.UI.Color.FromArgb(255, 58, 58, 58)),
            BorderThickness = new Thickness(0, 0, 0, 1),
            Padding = new Thickness(12, 8, 12, 8)
        };
        var headerGrid = new Grid();
        headerGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        headerGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

        var langTag = new Border
        {
            Background = yellow,
            CornerRadius = new CornerRadius(4),
            Padding = new Thickness(8, 2, 8, 2),
            HorizontalAlignment = HorizontalAlignment.Left,
            VerticalAlignment = VerticalAlignment.Center,
            Child = new TextBlock
            {
                Text = lang,
                FontFamily = codeFont,
                FontWeight = FontWeights.SemiBold,
                FontSize = 11,
                Foreground = ink
            }
        };
        Grid.SetColumn(langTag, 0);
        headerGrid.Children.Add(langTag);

        var copyBtn = new Button
        {
            Content = "Copy",
            FontFamily = codeFont,
            FontSize = 11,
            Padding = new Thickness(8, 4, 8, 4),
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(6)
        };
        copyBtn.Click += (_, _) =>
        {
            var pkg = new DataPackage();
            pkg.SetText(code);
            Clipboard.SetContent(pkg);
            copyBtn.Content = "Copied";
        };
        Grid.SetColumn(copyBtn, 1);
        headerGrid.Children.Add(copyBtn);
        header.Child = headerGrid;
        stack.Children.Add(header);

        var codeViewer = new ScrollViewer
        {
            HorizontalScrollBarVisibility = ScrollBarVisibility.Auto,
            VerticalScrollBarVisibility = ScrollBarVisibility.Disabled,
            Padding = new Thickness(12, 10, 12, 10),
            Content = new TextBlock
            {
                Text = code,
                FontFamily = codeFont,
                FontSize = 12,
                Foreground = fg,
                IsTextSelectionEnabled = true,
                TextWrapping = TextWrapping.NoWrap
            }
        };
        stack.Children.Add(codeViewer);
        container.Child = stack;
        return container;
    }

    private static Border BuildTable(
        List<string> rows,
        FontFamily displayFont,
        FontFamily uiFont,
        Brush textPrimary,
        Brush borderBrush,
        Brush headerBg)
    {
        var parsedRows = new List<string[]>();
        var maxCols = 0;
        foreach (var r in rows)
        {
            var cells = r.Trim('|').Split('|');
            for (var c = 0; c < cells.Length; c++) cells[c] = cells[c].Trim();
            parsedRows.Add(cells);
            if (cells.Length > maxCols) maxCols = cells.Length;
        }

        var grid = new Grid();
        for (var c = 0; c < maxCols; c++)
        {
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        }

        for (var r = 0; r < parsedRows.Count; r++)
        {
            grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            var isHeader = r == 0;
            for (var c = 0; c < maxCols; c++)
            {
                var cellText = c < parsedRows[r].Length ? StripInlineMarkdown(parsedRows[r][c]) : string.Empty;
                var cellBorder = new Border
                {
                    Background = isHeader ? headerBg : new SolidColorBrush(Colors.Transparent),
                    BorderBrush = borderBrush,
                    BorderThickness = new Thickness(0, isHeader ? 0 : 1, c < maxCols - 1 ? 1 : 0, 0),
                    Padding = new Thickness(10, 6, 10, 6),
                    Child = new TextBlock
                    {
                        Text = cellText,
                        FontFamily = isHeader ? displayFont : uiFont,
                        FontWeight = isHeader ? FontWeights.Bold : FontWeights.Normal,
                        FontSize = 12,
                        Foreground = textPrimary,
                        TextWrapping = TextWrapping.Wrap,
                        IsTextSelectionEnabled = true
                    }
                };
                Grid.SetRow(cellBorder, r);
                Grid.SetColumn(cellBorder, c);
                grid.Children.Add(cellBorder);
            }
        }

        return new Border
        {
            BorderBrush = borderBrush,
            BorderThickness = new Thickness(2),
            CornerRadius = new CornerRadius(8),
            Margin = new Thickness(0, 4, 0, 4),
            Child = grid
        };
    }
}
