using System;
using System.Collections.Generic;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace Nexora.Desktop.Services;

/// <summary>
/// Automatically switches two-column split grids to stacked rows on compact window widths (< 920px).
/// </summary>
public static class ResponsiveGridHelper
{
    private const double CompactBreakpoint = 920;
    private static readonly List<WeakReference<Grid>> RegisteredGrids = new();
    private static bool _lastCompact;

    public static readonly DependencyProperty IsSplitProperty =
        DependencyProperty.RegisterAttached(
            "IsSplit",
            typeof(bool),
            typeof(ResponsiveGridHelper),
            new PropertyMetadata(false, OnIsSplitChanged));

    public static bool GetIsSplit(DependencyObject obj) => (bool)obj.GetValue(IsSplitProperty);
    public static void SetIsSplit(DependencyObject obj, bool value) => obj.SetValue(IsSplitProperty, value);

    private static void OnIsSplitChanged(DependencyObject d, DependencyPropertyChangedEventArgs e)
    {
        if (d is not Grid grid || e.NewValue is not true)
        {
            return;
        }

        RegisteredGrids.Add(new WeakReference<Grid>(grid));
        ApplySplit(grid, _lastCompact);
        grid.Loaded += (_, _) => ApplySplit(grid, _lastCompact);
    }

    public static bool UpdateWindowWidth(double windowWidth)
    {
        var isCompact = windowWidth < CompactBreakpoint;
        if (_lastCompact == isCompact)
        {
            return isCompact;
        }
        _lastCompact = isCompact;

        for (var i = RegisteredGrids.Count - 1; i >= 0; i--)
        {
            if (RegisteredGrids[i].TryGetTarget(out var grid))
            {
                ApplySplit(grid, isCompact);
            }
            else
            {
                RegisteredGrids.RemoveAt(i);
            }
        }

        return isCompact;
    }

    private static void ApplySplit(Grid grid, bool isCompact)
    {
        if (grid.ColumnDefinitions.Count < 2 || grid.Children.Count < 2)
        {
            return;
        }

        while (grid.RowDefinitions.Count < 2)
        {
            grid.RowDefinitions.Add(new RowDefinition());
        }

        if (grid.Children[0] is not FrameworkElement firstPane || grid.Children[1] is not FrameworkElement secondPane)
        {
            return;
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
