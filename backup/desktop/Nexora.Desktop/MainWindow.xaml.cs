using System;
using System.Collections.Generic;
using System.ComponentModel;
using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;
using Nexora.Desktop.Models;
using Nexora.Desktop.Services;
using Nexora.Desktop.ViewModels;
using Nexora.Desktop.Views;
using Windows.Graphics;

namespace Nexora.Desktop;

public sealed partial class MainWindow : Window
{
    public MainViewModel ViewModel { get; }
    private readonly Dictionary<WorkspaceSection, UserControl> _sectionViews = new();
    private bool? _lastIsCompact;

    public MainWindow(MainViewModel viewModel)
    {
        ViewModel = viewModel ?? throw new ArgumentNullException(nameof(viewModel));
        InitializeComponent();

        FrameworkElement? root = Content as FrameworkElement;
        void OnThemeChanged(AppThemeMode mode)
        {
            if (root == null) return;
            ThemeResourceHelper.ApplyThemeMode(root, mode);
            ThemeResourceHelper.UpdateTitleBarCaptionColors(this, root.ActualTheme);
        }
        void OnRootActualThemeChanged(FrameworkElement sender, object args)
            => ThemeResourceHelper.UpdateTitleBarCaptionColors(this, sender.ActualTheme);
        void OnRootLoaded(object sender, RoutedEventArgs args)
        {
            if (root != null) UpdateTitleBarInset(root);
        }
        void OnViewModelPropertyChanged(object? sender, PropertyChangedEventArgs args)
        {
            if (args.PropertyName == nameof(MainViewModel.IsChatHistoryVisible))
            {
                UpdateHistoryOverlayBackdrop();
            }
        }
        void OnNavigationPropertyChanged(object? sender, PropertyChangedEventArgs args)
        {
            if (args.PropertyName == nameof(WorkspaceNavigationState.ActiveSection))
            {
                ActivateSectionView(ViewModel.Navigation.ActiveSection);
            }
        }

        if (root != null)
        {
            root.DataContext = ViewModel;
            ThemeResourceHelper.ApplyThemeMode(root, ViewModel.CurrentThemeMode);
            ThemeResourceHelper.UpdateTitleBarCaptionColors(this, root.ActualTheme);
            ViewModel.ThemeChanged += OnThemeChanged;
            root.ActualThemeChanged += OnRootActualThemeChanged;
            root.Loaded += OnRootLoaded;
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

        ViewModel.PropertyChanged += OnViewModelPropertyChanged;
        ViewModel.Navigation.PropertyChanged += OnNavigationPropertyChanged;
        SizeChanged += OnWindowSizeChanged;

        Closed += (_, _) =>
        {
            ViewModel.ThemeChanged -= OnThemeChanged;
            ViewModel.PropertyChanged -= OnViewModelPropertyChanged;
            ViewModel.Navigation.PropertyChanged -= OnNavigationPropertyChanged;
            SizeChanged -= OnWindowSizeChanged;
            if (root != null)
            {
                root.ActualThemeChanged -= OnRootActualThemeChanged;
                root.Loaded -= OnRootLoaded;
            }
        };

        ThemeResourceHelper.ApplyWindowIcon(this, "NEXORA — Local Autonomous Intelligence");
        AppWindow.Resize(new SizeInt32(1240, 820));
        ApplyResponsiveLayout(1240);
        ActivateSectionView(ViewModel.Navigation.ActiveSection);
    }

    private void ActivateSectionView(WorkspaceSection section)
    {
        if (WorkspaceHostGrid == null)
        {
            return;
        }

        if (!_sectionViews.TryGetValue(section, out var activeView))
        {
            activeView = CreateSectionView(section);
            _sectionViews[section] = activeView;
            WorkspaceHostGrid.Children.Add(activeView);
        }

        foreach (var (key, view) in _sectionViews)
        {
            view.Visibility = key == section ? Visibility.Visible : Visibility.Collapsed;
        }
    }

    private static UserControl CreateSectionView(WorkspaceSection section) => section switch
    {
        WorkspaceSection.Chat => new ChatView(),
        WorkspaceSection.Tasks => new TasksView(),
        WorkspaceSection.Mcp => new McpView(),
        WorkspaceSection.Skills => new SkillsView(),
        WorkspaceSection.Models => new ModelsView(),
        WorkspaceSection.GeneratedTools => new ToolsView(),
        WorkspaceSection.Settings => new SettingsView(),
        _ => new ChatView()
    };

    private void UpdateTitleBarInset(FrameworkElement root)
    {
        if (AppTopBar == null || !AppWindowTitleBar.IsCustomizationSupported()) return;
        var scale = root.XamlRoot?.RasterizationScale ?? 1.0;
        if (scale <= 0) scale = 1.0;
        AppTopBar.UpdateCaptionButtonsInset(AppWindow.TitleBar.RightInset / scale);
    }

    private void HistoryOverlayBackdrop_Tapped(object sender, TappedRoutedEventArgs e)
        => ViewModel.IsChatHistoryOpen = false;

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

    private void OnWindowSizeChanged(object sender, WindowSizeChangedEventArgs args)
        => ApplyResponsiveLayout(args.Size.Width);

    private void ApplyResponsiveLayout(double windowWidth)
    {
        if (NavRailBorder != null)
        {
            NavRailBorder.Width = windowWidth < 600 ? 56 : 64;
        }

        var isCompact = ResponsiveGridHelper.UpdateWindowWidth(windowWidth);
        if (_lastIsCompact == isCompact)
        {
            return;
        }
        _lastIsCompact = isCompact;

        if (isCompact)
        {
            ViewModel.IsChatHistoryOpen = false;
        }

        if (WorkspaceBodyGrid != null && ChatHistoryPanel != null)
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

        UpdateHistoryOverlayBackdrop();
    }
}
