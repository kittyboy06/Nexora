using System;
using System.Collections.Generic;
using Microsoft.UI;
using Microsoft.UI.Dispatching;
using Microsoft.UI.Text;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Documents;
using Microsoft.UI.Xaml.Media;
using Nexora.Desktop.Services;
using Windows.ApplicationModel.DataTransfer;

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
    private readonly List<MarkdownBlock> _renderedBlocks = new();
    private DispatcherQueueTimer? _debounceTimer;
    private string _pendingMarkdown = string.Empty;

    public MarkdownMessageControl()
    {
        InitializeComponent();
        ActualThemeChanged += (_, _) => RenderMarkdown(MarkdownText, force: true);
        Loaded += (_, _) => RenderMarkdown(MarkdownText, force: false);
        Unloaded += (_, _) => _debounceTimer?.Stop();
    }

    private static void OnMarkdownTextChanged(DependencyObject d, DependencyPropertyChangedEventArgs e)
    {
        if (d is MarkdownMessageControl ctrl)
        {
            ctrl.ScheduleRender(e.NewValue as string ?? string.Empty);
        }
    }

    private void ScheduleRender(string markdown)
    {
        _pendingMarkdown = markdown;

        // First render or small reset runs immediately; rapid streaming deltas debounce smoothly.
        if (string.IsNullOrEmpty(_lastRenderedMarkdown) || string.IsNullOrEmpty(markdown) || markdown.Length < _lastRenderedMarkdown.Length)
        {
            _debounceTimer?.Stop();
            RenderMarkdown(markdown, force: false);
            return;
        }

        if (_debounceTimer == null)
        {
            _debounceTimer = DispatcherQueue.CreateTimer();
            _debounceTimer.Interval = TimeSpan.FromMilliseconds(45);
            _debounceTimer.IsRepeating = false;
            _debounceTimer.Tick += (_, _) => RenderMarkdown(_pendingMarkdown, force: false);
        }

        if (!_debounceTimer.IsRunning)
        {
            _debounceTimer.Start();
        }
    }

    private void RenderMarkdown(string markdown, bool force)
    {
        var currentTheme = ActualTheme;
        if (!force && _lastRenderedTheme == currentTheme && string.Equals(_lastRenderedMarkdown, markdown, StringComparison.Ordinal))
        {
            return;
        }

        var themeChanged = _lastRenderedTheme != currentTheme;
        _lastRenderedMarkdown = markdown;
        _lastRenderedTheme = currentTheme;

        if (string.IsNullOrWhiteSpace(markdown))
        {
            BlocksPanel.Children.Clear();
            _renderedBlocks.Clear();
            return;
        }

        var blocks = MarkdownBlockParser.ParseBlocks(markdown);
        if (force || themeChanged)
        {
            BlocksPanel.Children.Clear();
            _renderedBlocks.Clear();
        }

        var isDark = currentTheme == ElementTheme.Dark;
        var displayFont = ThemeResourceHelper.ResolveFont("FontFamilyDisplay", "Segoe UI Variable");
        var uiFont = ThemeResourceHelper.ResolveFont("FontFamilyUi", "Segoe UI Variable");
        var codeFont = ThemeResourceHelper.ResolveFont("FontFamilyCode", "Consolas");
        var textPrimary = ThemeResourceHelper.ResolveBrush("TextPrimaryBrush", isDark
            ? Windows.UI.Color.FromArgb(255, 245, 238, 220)
            : Windows.UI.Color.FromArgb(255, 23, 23, 23), this);
        var textSecondary = ThemeResourceHelper.ResolveBrush("TextSecondaryBrush", isDark
            ? Windows.UI.Color.FromArgb(255, 184, 178, 167)
            : Windows.UI.Color.FromArgb(255, 98, 95, 88), this);
        var borderBrush = ThemeResourceHelper.ResolveBrush("BorderBrush", isDark
            ? Windows.UI.Color.FromArgb(255, 230, 223, 206)
            : Windows.UI.Color.FromArgb(255, 23, 23, 23), this);
        var surfaceSecondary = ThemeResourceHelper.ResolveBrush("SurfaceSecondaryBrush", isDark
            ? Windows.UI.Color.FromArgb(255, 48, 48, 48)
            : Windows.UI.Color.FromArgb(255, 239, 231, 213), this);

        // Trim trailing stale blocks when shrunk, and only update changed/appended blocks during streaming.
        while (_renderedBlocks.Count > blocks.Count)
        {
            var lastIdx = _renderedBlocks.Count - 1;
            _renderedBlocks.RemoveAt(lastIdx);
            BlocksPanel.Children.RemoveAt(lastIdx);
        }

        for (var i = 0; i < blocks.Count; i++)
        {
            var block = blocks[i];
            if (i < _renderedBlocks.Count)
            {
                if (AreBlocksEquivalent(_renderedBlocks[i], block))
                {
                    continue;
                }

                var rebuilt = BuildBlockElement(block, displayFont, uiFont, codeFont, textPrimary, textSecondary, borderBrush, surfaceSecondary);
                _renderedBlocks[i] = block;
                BlocksPanel.Children[i] = rebuilt;
            }
            else
            {
                var created = BuildBlockElement(block, displayFont, uiFont, codeFont, textPrimary, textSecondary, borderBrush, surfaceSecondary);
                _renderedBlocks.Add(block);
                BlocksPanel.Children.Add(created);
            }
        }
    }

    private static bool AreBlocksEquivalent(MarkdownBlock left, MarkdownBlock right)
    {
        if (left.GetType() != right.GetType())
        {
            return false;
        }

        return (left, right) switch
        {
            (MarkdownHeadingBlock a, MarkdownHeadingBlock b) => a == b,
            (MarkdownCodeBlock a, MarkdownCodeBlock b) => a == b,
            (MarkdownHorizontalRuleBlock, MarkdownHorizontalRuleBlock) => true,
            (MarkdownParagraphBlock a, MarkdownParagraphBlock b) => SequenceEquals(a.Inlines, b.Inlines),
            (MarkdownListItemBlock a, MarkdownListItemBlock b) => a.Marker == b.Marker && SequenceEquals(a.Inlines, b.Inlines),
            (MarkdownTableBlock a, MarkdownTableBlock b) => TableEquals(a.Rows, b.Rows),
            _ => false
        };
    }

    private static bool SequenceEquals<T>(IReadOnlyList<T> a, IReadOnlyList<T> b)
    {
        if (a.Count != b.Count) return false;
        for (var i = 0; i < a.Count; i++)
        {
            if (!EqualityComparer<T>.Default.Equals(a[i], b[i])) return false;
        }
        return true;
    }

    private static bool TableEquals(IReadOnlyList<IReadOnlyList<string>> a, IReadOnlyList<IReadOnlyList<string>> b)
    {
        if (a.Count != b.Count) return false;
        for (var r = 0; r < a.Count; r++)
        {
            if (!SequenceEquals(a[r], b[r])) return false;
        }
        return true;
    }

    private FrameworkElement BuildBlockElement(
        MarkdownBlock block,
        FontFamily displayFont,
        FontFamily uiFont,
        FontFamily codeFont,
        Brush textPrimary,
        Brush textSecondary,
        Brush borderBrush,
        Brush surfaceSecondary) => block switch
    {
        MarkdownHeadingBlock h => BuildHeading(h, displayFont, textPrimary),
        MarkdownCodeBlock c => BuildCodeBlock(c.Code, c.Language, codeFont, borderBrush),
        MarkdownHorizontalRuleBlock => new Border
        {
            Height = 2,
            Background = borderBrush,
            Margin = new Thickness(0, 4, 0, 4)
        },
        MarkdownTableBlock t => BuildTable(t.Rows, displayFont, uiFont, textPrimary, borderBrush, surfaceSecondary),
        MarkdownListItemBlock l => BuildListItem(l, uiFont, codeFont, textPrimary, textSecondary),
        MarkdownParagraphBlock p => BuildRichTextBlock(p.Inlines, uiFont, codeFont, textPrimary, 14),
        _ => new Grid()
    };

    private static TextBlock BuildHeading(MarkdownHeadingBlock heading, FontFamily displayFont, Brush textPrimary)
    {
        var size = heading.Level switch
        {
            1 => 20.0,
            2 => 17.0,
            3 => 15.0,
            _ => 14.0
        };
        return new TextBlock
        {
            Text = heading.Text,
            FontFamily = displayFont,
            FontWeight = FontWeights.Bold,
            FontSize = size,
            Foreground = textPrimary,
            TextWrapping = TextWrapping.Wrap,
            IsTextSelectionEnabled = true,
            Margin = new Thickness(0, 6, 0, 2)
        };
    }

    private static Grid BuildListItem(
        MarkdownListItemBlock item,
        FontFamily uiFont,
        FontFamily codeFont,
        Brush textPrimary,
        Brush textSecondary)
    {
        var row = new Grid { ColumnSpacing = 8, Margin = new Thickness(4, 1, 0, 1) };
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

        var markerTb = new TextBlock
        {
            Text = item.Marker,
            FontFamily = codeFont,
            FontWeight = FontWeights.SemiBold,
            FontSize = 13,
            Foreground = textSecondary,
            VerticalAlignment = VerticalAlignment.Top,
            Margin = new Thickness(0, 1, 0, 0)
        };
        Grid.SetColumn(markerTb, 0);
        row.Children.Add(markerTb);

        var contentBlock = BuildRichTextBlock(item.Inlines, uiFont, codeFont, textPrimary, 14);
        Grid.SetColumn(contentBlock, 1);
        row.Children.Add(contentBlock);
        return row;
    }

    private static RichTextBlock BuildRichTextBlock(
        IReadOnlyList<MarkdownInlineRun> runs,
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
        foreach (var run in runs)
        {
            var r = new Run { Text = run.Text };
            if (run.IsBold)
            {
                r.FontWeight = FontWeights.Bold;
            }
            if (run.IsCode)
            {
                r.FontFamily = codeFont;
                r.FontWeight = FontWeights.Medium;
            }
            paragraph.Inlines.Add(r);
        }

        rtb.Blocks.Add(paragraph);
        return rtb;
    }

    private Border BuildCodeBlock(string code, string lang, FontFamily codeFont, Brush borderBrush)
    {
        var bg = ThemeResourceHelper.ResolveBrush("CodeBlockBgBrush", Windows.UI.Color.FromArgb(255, 25, 25, 25), this);
        var fg = ThemeResourceHelper.ResolveBrush("CodeBlockTextBrush", Windows.UI.Color.FromArgb(255, 245, 238, 220), this);
        var yellow = ThemeResourceHelper.ResolveBrush("HighlightYellowBrush", Windows.UI.Color.FromArgb(255, 255, 206, 50), this);
        var ink = ThemeResourceHelper.ResolveBrush("InkBlackBrush", Windows.UI.Color.FromArgb(255, 23, 23, 23), this);

        var container = new Border
        {
            Background = bg,
            BorderBrush = borderBrush,
            BorderThickness = new Thickness(2),
            CornerRadius = new CornerRadius(12),
            Margin = new Thickness(0, 4, 0, 4)
        };

        var stack = new StackPanel();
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

        stack.Children.Add(new ScrollViewer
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
        });
        container.Child = stack;
        return container;
    }

    private static Border BuildTable(
        IReadOnlyList<IReadOnlyList<string>> parsedRows,
        FontFamily displayFont,
        FontFamily uiFont,
        Brush textPrimary,
        Brush borderBrush,
        Brush headerBg)
    {
        var maxCols = 0;
        foreach (var row in parsedRows)
        {
            if (row.Count > maxCols) maxCols = row.Count;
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
                var cellText = c < parsedRows[r].Count ? parsedRows[r][c] : string.Empty;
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
