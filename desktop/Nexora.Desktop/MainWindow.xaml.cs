using System;
using System.Collections.Generic;
using System.Collections.Specialized;
using System.IO;
using System.Threading.Tasks;
using Microsoft.UI;
using Microsoft.UI.Input;
using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;
using Microsoft.UI.Xaml.Media;
using Nexora.Desktop.Models;
using Nexora.Desktop.ViewModels;
using Windows.Graphics;
using Windows.Storage.Pickers;
using Windows.System;
using WinRT.Interop;

namespace Nexora.Desktop;

public sealed partial class MainWindow : Window
{
    public MainViewModel ViewModel { get; }
    private readonly List<Grid> _responsiveGrids = new();
    private bool? _lastIsCompact;

    public MainWindow(MainViewModel viewModel)
    {
        ViewModel = viewModel ?? throw new ArgumentNullException(nameof(viewModel));
        this.InitializeComponent();

        if (Content is FrameworkElement root)
        {
            root.DataContext = ViewModel;
            CollectResponsiveGrids(root);

            ApplyThemeMode(root, ViewModel.CurrentThemeMode);
            ViewModel.ThemeChanged += mode => ApplyThemeMode(root, mode);
            root.ActualThemeChanged += (_, _) => UpdateTitleBarCaptionColors(root);
            root.Loaded += (_, _) => UpdateTitleBarInset(root);
        }

        ExtendsContentIntoTitleBar = true;
        if (AppTopBar != null)
        {
            SetTitleBar(AppTopBar.DragRegion);
        }
        if (AppWindowTitleBar.IsCustomizationSupported())
        {
            AppWindow.TitleBar.PreferredHeightOption = TitleBarHeightOption.Tall;
        }

        ViewModel.Chat.Turns.CollectionChanged += OnChatTurnsChanged;
        ViewModel.PropertyChanged += (_, args) =>
        {
            if (args.PropertyName == nameof(MainViewModel.IsChatHistoryVisible))
            {
                UpdateHistoryOverlayBackdrop();
            }
        };

        Title = "NEXORA — Local Autonomous Intelligence";
        var iconPath = Path.Combine(AppContext.BaseDirectory, "Assets", "nexora-logo.ico");
        if (File.Exists(iconPath))
        {
            AppWindow.SetIcon(iconPath);
        }
        AppWindow.Resize(new SizeInt32(1240, 820));
        this.SizeChanged += OnWindowSizeChanged;
        ApplyResponsiveLayout(1240);
    }

    private void ApplyThemeMode(FrameworkElement root, AppThemeMode mode)
    {
        root.RequestedTheme = mode switch
        {
            AppThemeMode.Light => ElementTheme.Light,
            AppThemeMode.Dark => ElementTheme.Dark,
            _ => ElementTheme.Default
        };
        UpdateTitleBarCaptionColors(root);
    }

    private void UpdateTitleBarCaptionColors(FrameworkElement root)
    {
        if (!AppWindowTitleBar.IsCustomizationSupported()) return;

        var titleBar = AppWindow.TitleBar;
        var isDark = root.ActualTheme == ElementTheme.Dark;

        var fg = isDark
            ? Windows.UI.Color.FromArgb(255, 245, 238, 220)
            : Windows.UI.Color.FromArgb(255, 23, 23, 23);
        var hoverBg = isDark
            ? Windows.UI.Color.FromArgb(255, 48, 48, 48)
            : Windows.UI.Color.FromArgb(255, 226, 217, 197);
        var pressedBg = isDark
            ? Windows.UI.Color.FromArgb(255, 64, 64, 64)
            : Windows.UI.Color.FromArgb(255, 210, 200, 178);
        var inactiveFg = isDark
            ? Windows.UI.Color.FromArgb(255, 143, 138, 128)
            : Windows.UI.Color.FromArgb(255, 123, 119, 110);

        titleBar.ButtonBackgroundColor = Colors.Transparent;
        titleBar.ButtonInactiveBackgroundColor = Colors.Transparent;
        titleBar.ButtonForegroundColor = fg;
        titleBar.ButtonInactiveForegroundColor = inactiveFg;
        titleBar.ButtonHoverBackgroundColor = hoverBg;
        titleBar.ButtonHoverForegroundColor = fg;
        titleBar.ButtonPressedBackgroundColor = pressedBg;
        titleBar.ButtonPressedForegroundColor = fg;
    }

    private void UpdateTitleBarInset(FrameworkElement root)
    {
        if (AppTopBar == null || !AppWindowTitleBar.IsCustomizationSupported()) return;
        var scale = root.XamlRoot?.RasterizationScale ?? 1.0;
        if (scale <= 0) scale = 1.0;
        AppTopBar.UpdateCaptionButtonsInset(AppWindow.TitleBar.RightInset / scale);
    }

    private void OnChatTurnsChanged(object? sender, NotifyCollectionChangedEventArgs e)
    {
        if (ChatTranscriptScrollViewer == null) return;
        DispatcherQueue.TryEnqueue(() =>
        {
            ChatTranscriptScrollViewer.ChangeView(null, ChatTranscriptScrollViewer.ScrollableHeight, null);
        });
    }

    private void ChatComposerBox_KeyDown(object sender, KeyRoutedEventArgs e)
    {
        if (e.Key != VirtualKey.Enter)
        {
            return;
        }

        var shiftState = InputKeyboardSource.GetKeyStateForCurrentThread(VirtualKey.Shift);
        if ((shiftState & Windows.UI.Core.CoreVirtualKeyStates.Down) == Windows.UI.Core.CoreVirtualKeyStates.Down)
        {
            return;
        }

        if (ViewModel.Chat.SendMessageCommand.CanExecute(null))
        {
            ViewModel.Chat.SendMessageCommand.Execute(null);
            e.Handled = true;
        }
    }

    private void OpenCompanion_Click(object sender, RoutedEventArgs e)
    {
        App.ShowCompanionWindow();
    }

    private async Task<string?> PickFolderAsync()
    {
        var picker = new FolderPicker
        {
            SuggestedStartLocation = PickerLocationId.ComputerFolder
        };
        picker.FileTypeFilter.Add("*");
        var hwnd = WindowNative.GetWindowHandle(this);
        InitializeWithWindow.Initialize(picker, hwnd);
        var folder = await picker.PickSingleFolderAsync();
        return folder?.Path;
    }

    private async void BrowseModelsDir_Click(object sender, RoutedEventArgs e)
    {
        var path = await PickFolderAsync();
        if (!string.IsNullOrWhiteSpace(path))
        {
            ViewModel.Models.ModelsDir = path;
            await ViewModel.Models.ApplyModelsDirectoryCommand.ExecuteAsync(null);
        }
    }

    private async void BrowseSkillFolder_Click(object sender, RoutedEventArgs e)
    {
        var path = await PickFolderAsync();
        if (!string.IsNullOrWhiteSpace(path))
        {
            ViewModel.Skills.ImportFolderPath = path;
        }
    }

    private async void BrowseMcpWorkingDir_Click(object sender, RoutedEventArgs e)
    {
        var path = await PickFolderAsync();
        if (!string.IsNullOrWhiteSpace(path))
        {
            ViewModel.Mcp.NewServerWorkingDir = path;
        }
    }

    private void HistoryOverlayBackdrop_Tapped(object sender, TappedRoutedEventArgs e)
    {
        ViewModel.IsChatHistoryOpen = false;
    }

    private void UpdateHistoryOverlayBackdrop()
    {
        if (ChatHistoryOverlayBackdrop == null) return;
        ChatHistoryOverlayBackdrop.Visibility = (_lastIsCompact == true && ViewModel.IsChatHistoryVisible)
            ? Visibility.Visible
            : Visibility.Collapsed;
    }

    private void HistoryItem_Click(object sender, RoutedEventArgs e)
    {
        if (!ViewModel.IsChatViewVisible)
        {
            ViewModel.ShowChatView();
        }
        if (_lastIsCompact == true)
        {
            ViewModel.IsChatHistoryOpen = false;
        }
    }

    private void CollectResponsiveGrids(DependencyObject parent)
    {
        var count = VisualTreeHelper.GetChildrenCount(parent);
        for (var i = 0; i < count; i++)
        {
            var child = VisualTreeHelper.GetChild(parent, i);
            if (child is Grid g && string.Equals(g.Tag as string, "ResponsiveSplit", StringComparison.Ordinal))
            {
                _responsiveGrids.Add(g);
            }
            CollectResponsiveGrids(child);
        }
    }

    private void OnWindowSizeChanged(object sender, WindowSizeChangedEventArgs args)
    {
        ApplyResponsiveLayout(args.Size.Width);
    }

    private void ApplyResponsiveLayout(double windowWidth)
    {
        bool isCompact = windowWidth < 920;
        if (_lastIsCompact == isCompact)
        {
            return;
        }
        _lastIsCompact = isCompact;

        if (isCompact)
        {
            ViewModel.IsChatHistoryOpen = false;
        }

        if (WorkspaceBodyGrid != null && ChatHistoryPanel != null && WorkspaceHostGrid != null)
        {
            if (isCompact)
            {
                WorkspaceBodyGrid.ColumnDefinitions[1].Width = new GridLength(0, GridUnitType.Pixel);
                Grid.SetColumn(ChatHistoryPanel, 2);
                ChatHistoryPanel.HorizontalAlignment = HorizontalAlignment.Left;
                ChatHistoryPanel.Width = 270;
                Canvas.SetZIndex(ChatHistoryPanel, 20);
                if (ChatHistoryOverlayBackdrop != null)
                {
                    Grid.SetColumn(ChatHistoryOverlayBackdrop, 2);
                    Canvas.SetZIndex(ChatHistoryOverlayBackdrop, 15);
                }
            }
            else
            {
                WorkspaceBodyGrid.ColumnDefinitions[1].Width = GridLength.Auto;
                Grid.SetColumn(ChatHistoryPanel, 1);
                ChatHistoryPanel.HorizontalAlignment = HorizontalAlignment.Stretch;
                ChatHistoryPanel.Width = 264;
                Canvas.SetZIndex(ChatHistoryPanel, 0);
                if (ChatHistoryOverlayBackdrop != null)
                {
                    Canvas.SetZIndex(ChatHistoryOverlayBackdrop, -1);
                }
            }
        }

        if (NavRailBorder != null)
        {
            NavRailBorder.Width = windowWidth < 600 ? 56 : 64;
        }
        UpdateHistoryOverlayBackdrop();

        foreach (var grid in _responsiveGrids)
        {
            if (grid.ColumnDefinitions.Count < 2 || grid.Children.Count < 2)
            {
                continue;
            }

            while (grid.RowDefinitions.Count < 2)
            {
                grid.RowDefinitions.Add(new RowDefinition());
            }

            if (grid.Children[0] is not FrameworkElement firstPane || grid.Children[1] is not FrameworkElement secondPane)
            {
                continue;
            }

            if (isCompact)
            {
                grid.ColumnDefinitions[0].MinWidth = 0;
                grid.ColumnDefinitions[0].MaxWidth = double.PositiveInfinity;
                grid.ColumnDefinitions[0].Width = new GridLength(1, GridUnitType.Star);
                grid.ColumnDefinitions[1].Width = new GridLength(0, GridUnitType.Pixel);

                grid.RowDefinitions[0].Height = new GridLength(0.42, GridUnitType.Star);
                grid.RowDefinitions[1].Height = new GridLength(0.58, GridUnitType.Star);
                grid.ColumnSpacing = 0;
                grid.RowSpacing = 12;

                Grid.SetColumn(firstPane, 0);
                Grid.SetRow(firstPane, 0);
                Grid.SetColumn(secondPane, 0);
                Grid.SetRow(secondPane, 1);
            }
            else
            {
                grid.ColumnDefinitions[0].MinWidth = 240;
                grid.ColumnDefinitions[0].MaxWidth = 460;
                grid.ColumnDefinitions[0].Width = new GridLength(0.36, GridUnitType.Star);
                grid.ColumnDefinitions[1].Width = new GridLength(0.64, GridUnitType.Star);

                grid.RowDefinitions[0].Height = new GridLength(1, GridUnitType.Star);
                grid.RowDefinitions[1].Height = new GridLength(0, GridUnitType.Pixel);
                grid.ColumnSpacing = 16;
                grid.RowSpacing = 0;

                Grid.SetColumn(firstPane, 0);
                Grid.SetRow(firstPane, 0);
                Grid.SetColumn(secondPane, 1);
                Grid.SetRow(secondPane, 0);
            }
        }
    }
}
