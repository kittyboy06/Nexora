using System;
using System.IO;
using Microsoft.UI;
using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Media;
using Nexora.Desktop.Models;

namespace Nexora.Desktop.Services;

/// <summary>
/// Centralizes WinUI theme brush/font lookup and shared window chrome styling across windows and controls.
/// </summary>
internal static class ThemeResourceHelper
{
    public static SolidColorBrush ResolveBrush(string resourceKey, Windows.UI.Color fallback, FrameworkElement? context = null)
    {
        try
        {
            var resDict = Application.Current?.Resources;
            if (resDict == null)
            {
                return new SolidColorBrush(fallback);
            }

            var actualTheme = context?.ActualTheme
                ?? (App.MainWindowInstance?.Content as FrameworkElement)?.ActualTheme
                ?? ElementTheme.Dark;
            var primaryKey = actualTheme == ElementTheme.Light ? "Light" : "Dark";
            string[] themeOrder = actualTheme == ElementTheme.Light
                ? new[] { "Light", "Default" }
                : new[] { "Dark", "Default" };

            if (TryFindBrushInDictionary(resDict, resourceKey, themeOrder, out var directBrush))
            {
                return directBrush!;
            }

            foreach (var merged in resDict.MergedDictionaries)
            {
                if (TryFindBrushInDictionary(merged, resourceKey, themeOrder, out var mergedBrush))
                {
                    return mergedBrush!;
                }
            }
        }
        catch
        {
            // Fallback for non-UI or designer environments
        }

        return new SolidColorBrush(fallback);
    }

    private static bool TryFindBrushInDictionary(
        ResourceDictionary dict,
        string resourceKey,
        string[] themeKeys,
        out SolidColorBrush? brush)
    {
        foreach (var themeKey in themeKeys)
        {
            if (dict.ThemeDictionaries.TryGetValue(themeKey, out var themeObj)
                && themeObj is ResourceDictionary themeDict
                && themeDict.TryGetValue(resourceKey, out var themedVal)
                && themedVal is SolidColorBrush themedBrush)
            {
                brush = themedBrush;
                return true;
            }
        }

        foreach (var nested in dict.MergedDictionaries)
        {
            if (TryFindBrushInDictionary(nested, resourceKey, themeKeys, out brush))
            {
                return true;
            }
        }

        if (dict.TryGetValue(resourceKey, out var directVal) && directVal is SolidColorBrush directBrush)
        {
            brush = directBrush;
            return true;
        }

        brush = null;
        return false;
    }

    public static FontFamily ResolveFont(string key, string fallback)
    {
        try
        {
            var resDict = Application.Current?.Resources;
            if (resDict != null && TryFindFontInDictionary(resDict, key, out var font))
            {
                return font!;
            }
        }
        catch
        {
            // Fallback below
        }
        return new FontFamily(fallback);
    }

    private static bool TryFindFontInDictionary(ResourceDictionary dict, string key, out FontFamily? font)
    {
        if (dict.TryGetValue(key, out var val) && val is FontFamily directFont)
        {
            font = directFont;
            return true;
        }
        foreach (var nested in dict.MergedDictionaries)
        {
            if (TryFindFontInDictionary(nested, key, out font))
            {
                return true;
            }
        }
        font = null;
        return false;
    }

    public static void ApplyThemeMode(FrameworkElement root, AppThemeMode mode)
    {
        root.RequestedTheme = mode switch
        {
            AppThemeMode.Light => ElementTheme.Light,
            AppThemeMode.Dark => ElementTheme.Dark,
            _ => ElementTheme.Default
        };
    }

    public static void ApplyWindowIcon(Window window, string title)
    {
        window.Title = title;
        var iconPath = Path.Combine(AppContext.BaseDirectory, "Assets", "nexora-logo.ico");
        if (File.Exists(iconPath))
        {
            window.AppWindow.SetIcon(iconPath);
        }
    }

    public static void UpdateTitleBarCaptionColors(Window window, ElementTheme actualTheme)
    {
        if (!AppWindowTitleBar.IsCustomizationSupported())
        {
            return;
        }

        var titleBar = window.AppWindow.TitleBar;
        var isDark = actualTheme == ElementTheme.Dark;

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
}
