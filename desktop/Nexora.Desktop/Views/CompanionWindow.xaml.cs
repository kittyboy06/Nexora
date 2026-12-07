using System;
using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml;
using Nexora.Desktop.Models;
using Nexora.Desktop.Services;
using Nexora.Desktop.ViewModels;
using Windows.Graphics;

namespace Nexora.Desktop.Views;

public sealed partial class CompanionWindow : Window
{
    public MainViewModel ViewModel { get; }

    public CompanionWindow(MainViewModel viewModel)
    {
        ViewModel = viewModel ?? throw new ArgumentNullException(nameof(viewModel));
        InitializeComponent();

        if (Content is FrameworkElement root)
        {
            root.DataContext = ViewModel;
            ThemeResourceHelper.ApplyThemeMode(root, ViewModel.CurrentThemeMode);
            void OnThemeChanged(AppThemeMode mode) => ThemeResourceHelper.ApplyThemeMode(root, mode);
            ViewModel.ThemeChanged += OnThemeChanged;
            Closed += (_, _) => ViewModel.ThemeChanged -= OnThemeChanged;
        }

        ThemeResourceHelper.ApplyWindowIcon(this, "NEXORA Companion");
        ConfigurePresenterAndPosition();

        OpenDashboardButton.Click += OnOpenDashboardClick;
        FooterDashboardButton.Click += OnOpenDashboardClick;
        Closed += (_, _) =>
        {
            OpenDashboardButton.Click -= OnOpenDashboardClick;
            FooterDashboardButton.Click -= OnOpenDashboardClick;
        };
    }

    private void ConfigurePresenterAndPosition()
    {
        if (AppWindow.Presenter is OverlappedPresenter presenter)
        {
            presenter.IsAlwaysOnTop = true;
            presenter.IsResizable = false;
        }

        var displayArea = DisplayArea.GetFromWindowId(AppWindow.Id, DisplayAreaFallback.Primary);
        if (displayArea != null)
        {
            const int width = 360;
            const int height = 500;
            var x = displayArea.WorkArea.X + displayArea.WorkArea.Width - width - 24;
            var y = displayArea.WorkArea.Y + displayArea.WorkArea.Height - height - 24;
            AppWindow.MoveAndResize(new RectInt32(x, y, width, height));
        }
    }

    private void OnOpenDashboardClick(object sender, RoutedEventArgs e)
        => App.MainWindowInstance?.Activate();
}
