using System;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Data;
using Microsoft.UI.Xaml.Media;

namespace Nexora.Desktop.Converters;

public class BoolToVisibilityConverter : IValueConverter
{
    public object Convert(object value, Type targetType, object parameter, string language)
        => value is true ? Visibility.Visible : Visibility.Collapsed;

    public object ConvertBack(object value, Type targetType, object parameter, string language)
        => value is Visibility v && v == Visibility.Visible;
}

public class InverseBoolToVisibilityConverter : IValueConverter
{
    public object Convert(object value, Type targetType, object parameter, string language)
        => value is true ? Visibility.Collapsed : Visibility.Visible;

    public object ConvertBack(object value, Type targetType, object parameter, string language)
        => value is Visibility v && v != Visibility.Visible;
}

public class NullToVisibilityConverter : IValueConverter
{
    public object Convert(object value, Type targetType, object parameter, string language)
        => value != null ? Visibility.Visible : Visibility.Collapsed;

    public object ConvertBack(object value, Type targetType, object parameter, string language)
        => throw new NotImplementedException();
}

internal static class ResourceLookup
{
    public static SolidColorBrush GetBrush(string resourceKey, Windows.UI.Color fallback)
    {
        try
        {
            var resDict = Application.Current?.Resources;
            if (resDict != null)
            {
                var themeKey = (App.MainWindowInstance?.Content as FrameworkElement)?.ActualTheme == ElementTheme.Light
                    ? "Light"
                    : "Dark";

                foreach (var merged in resDict.MergedDictionaries)
                {
                    if (merged.ThemeDictionaries.TryGetValue(themeKey, out var themeObj)
                        && themeObj is ResourceDictionary themeDict
                        && themeDict.TryGetValue(resourceKey, out var themedRes)
                        && themedRes is SolidColorBrush themedBrush)
                    {
                        return themedBrush;
                    }
                }

                if (resDict.TryGetValue(resourceKey, out var res) && res is SolidColorBrush brush)
                {
                    return brush;
                }
            }
        }
        catch
        {
            // Fallback for non-UI or test runner environments
        }
        return new SolidColorBrush(fallback);
    }
}

public class StatusToBrushConverter : IValueConverter
{
    public object Convert(object value, Type targetType, object parameter, string language)
    {
        if (value is bool b)
        {
            return b
                ? ResourceLookup.GetBrush("MintGreenBrush", Windows.UI.Color.FromArgb(255, 155, 203, 154))
                : ResourceLookup.GetBrush("PaperCoralBrush", Windows.UI.Color.FromArgb(255, 255, 120, 102));
        }

        var statusStr = value?.ToString()?.ToUpperInvariant() ?? "";

        return statusStr switch
        {
            "COMPLETED" or "HEALTHY" => ResourceLookup.GetBrush("MintGreenBrush", Windows.UI.Color.FromArgb(255, 155, 203, 154)),
            "EXECUTING" or "RUNNING" or "PLANNING" or "ROUTING" => ResourceLookup.GetBrush("AccentBlueBrush", Windows.UI.Color.FromArgb(255, 77, 117, 245)),
            "WAITING_APPROVAL" => ResourceLookup.GetBrush("HighlightYellowBrush", Windows.UI.Color.FromArgb(255, 255, 206, 50)),
            "BLOCKED" or "FAILED" or "ERROR" => ResourceLookup.GetBrush("PaperCoralBrush", Windows.UI.Color.FromArgb(255, 255, 120, 102)),
            "CANCELLED" => ResourceLookup.GetBrush("MutedBlueGreyBrush", Windows.UI.Color.FromArgb(255, 199, 201, 216)),
            _ => ResourceLookup.GetBrush("ScrapbookVintagePaperBrush", Windows.UI.Color.FromArgb(255, 230, 221, 168)),
        };
    }

    public object ConvertBack(object value, Type targetType, object parameter, string language)
        => throw new NotImplementedException();
}

public class StatusToGlyphConverter : IValueConverter
{
    public object Convert(object value, Type targetType, object parameter, string language)
    {
        if (value is bool b)
        {
            return b ? "\uE73E" : "\uE711";
        }

        var statusStr = value?.ToString()?.ToUpperInvariant() ?? "";

        return statusStr switch
        {
            "COMPLETED" or "HEALTHY" => "\uE73E",
            "EXECUTING" or "RUNNING" => "\uE768",
            "PLANNING" or "ROUTING" => "\uE945",
            "WAITING_APPROVAL" => "\uE7BA",
            "BLOCKED" => "\uE71A",
            "FAILED" or "ERROR" => "\uE711",
            "CANCELLED" => "\uE71A",
            _ => "\uE823",
        };
    }

    public object ConvertBack(object value, Type targetType, object parameter, string language)
        => throw new NotImplementedException();
}

public class BoolToActiveNavBrushConverter : IValueConverter
{
    public object Convert(object value, Type targetType, object parameter, string language)
        => value is true
            ? ResourceLookup.GetBrush("HighlightYellowBrush", Windows.UI.Color.FromArgb(255, 255, 206, 50))
            : new SolidColorBrush(Microsoft.UI.Colors.Transparent);

    public object ConvertBack(object value, Type targetType, object parameter, string language)
        => throw new NotImplementedException();
}

public class BoolToActiveNavForegroundConverter : IValueConverter
{
    public object Convert(object value, Type targetType, object parameter, string language)
        => value is true
            ? ResourceLookup.GetBrush("HighlightYellowTextBrush", Windows.UI.Color.FromArgb(255, 23, 23, 23))
            : ResourceLookup.GetBrush("TextPrimaryBrush", Windows.UI.Color.FromArgb(255, 23, 23, 23));

    public object ConvertBack(object value, Type targetType, object parameter, string language)
        => throw new NotImplementedException();
}

public class BoolToSegmentedBrushConverter : IValueConverter
{
    public object Convert(object value, Type targetType, object parameter, string language)
        => value is true
            ? ResourceLookup.GetBrush("HighlightYellowBrush", Windows.UI.Color.FromArgb(255, 255, 206, 50))
            : ResourceLookup.GetBrush("SurfaceBrush", Windows.UI.Color.FromArgb(255, 255, 255, 255));

    public object ConvertBack(object value, Type targetType, object parameter, string language)
        => throw new NotImplementedException();
}

public class BoolToEnabledLabelConverter : IValueConverter
{
    public object Convert(object value, Type targetType, object parameter, string language)
        => value is true ? "ACTIVE" : "DISABLED";

    public object ConvertBack(object value, Type targetType, object parameter, string language)
        => throw new NotImplementedException();
}

public class BoolToEnabledBrushConverter : IValueConverter
{
    public object Convert(object value, Type targetType, object parameter, string language)
        => value is true
            ? ResourceLookup.GetBrush("MintGreenBrush", Windows.UI.Color.FromArgb(255, 155, 203, 154))
            : ResourceLookup.GetBrush("MutedBlueGreyBrush", Windows.UI.Color.FromArgb(255, 199, 201, 216));

    public object ConvertBack(object value, Type targetType, object parameter, string language)
        => throw new NotImplementedException();
}
