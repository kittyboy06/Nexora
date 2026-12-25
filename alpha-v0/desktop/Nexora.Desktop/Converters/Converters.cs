using System;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Data;
using Microsoft.UI.Xaml.Media;
using Nexora.Desktop.Services;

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
        => throw new NotSupportedException();
}

public class StatusToBrushConverter : IValueConverter
{
    public object Convert(object value, Type targetType, object parameter, string language)
    {
        if (value is bool b)
        {
            return b
                ? ThemeResourceHelper.ResolveBrush("MintGreenBrush", Windows.UI.Color.FromArgb(255, 155, 203, 154))
                : ThemeResourceHelper.ResolveBrush("PaperCoralBrush", Windows.UI.Color.FromArgb(255, 255, 120, 102));
        }

        var statusStr = value?.ToString()?.ToUpperInvariant() ?? "";
        return statusStr switch
        {
            "COMPLETED" or "HEALTHY" => ThemeResourceHelper.ResolveBrush("MintGreenBrush", Windows.UI.Color.FromArgb(255, 155, 203, 154)),
            "EXECUTING" or "RUNNING" or "PLANNING" or "ROUTING" => ThemeResourceHelper.ResolveBrush("AccentBlueBrush", Windows.UI.Color.FromArgb(255, 77, 117, 245)),
            "WAITING_APPROVAL" => ThemeResourceHelper.ResolveBrush("HighlightYellowBrush", Windows.UI.Color.FromArgb(255, 255, 206, 50)),
            "BLOCKED" or "FAILED" or "ERROR" => ThemeResourceHelper.ResolveBrush("PaperCoralBrush", Windows.UI.Color.FromArgb(255, 255, 120, 102)),
            "CANCELLED" => ThemeResourceHelper.ResolveBrush("MutedBlueGreyBrush", Windows.UI.Color.FromArgb(255, 199, 201, 216)),
            _ => ThemeResourceHelper.ResolveBrush("ScrapbookVintagePaperBrush", Windows.UI.Color.FromArgb(255, 230, 221, 168)),
        };
    }

    public object ConvertBack(object value, Type targetType, object parameter, string language)
        => throw new NotSupportedException();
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
        => throw new NotSupportedException();
}

public class BoolToActiveNavBrushConverter : IValueConverter
{
    public object Convert(object value, Type targetType, object parameter, string language)
        => value is true
            ? ThemeResourceHelper.ResolveBrush("HighlightYellowBrush", Windows.UI.Color.FromArgb(255, 255, 206, 50))
            : new SolidColorBrush(Microsoft.UI.Colors.Transparent);

    public object ConvertBack(object value, Type targetType, object parameter, string language)
        => throw new NotSupportedException();
}

public class BoolToActiveNavForegroundConverter : IValueConverter
{
    public object Convert(object value, Type targetType, object parameter, string language)
        => value is true
            ? ThemeResourceHelper.ResolveBrush("HighlightYellowTextBrush", Windows.UI.Color.FromArgb(255, 23, 23, 23))
            : ThemeResourceHelper.ResolveBrush("TextPrimaryBrush", Windows.UI.Color.FromArgb(255, 23, 23, 23));

    public object ConvertBack(object value, Type targetType, object parameter, string language)
        => throw new NotSupportedException();
}

public class BoolToSegmentedBrushConverter : IValueConverter
{
    public object Convert(object value, Type targetType, object parameter, string language)
        => value is true
            ? ThemeResourceHelper.ResolveBrush("HighlightYellowBrush", Windows.UI.Color.FromArgb(255, 255, 206, 50))
            : ThemeResourceHelper.ResolveBrush("SurfaceBrush", Windows.UI.Color.FromArgb(255, 255, 255, 255));

    public object ConvertBack(object value, Type targetType, object parameter, string language)
        => throw new NotSupportedException();
}

public class BoolToEnabledLabelConverter : IValueConverter
{
    public object Convert(object value, Type targetType, object parameter, string language)
        => value is true ? "ACTIVE" : "DISABLED";

    public object ConvertBack(object value, Type targetType, object parameter, string language)
        => throw new NotSupportedException();
}

public class BoolToEnabledBrushConverter : IValueConverter
{
    public object Convert(object value, Type targetType, object parameter, string language)
        => value is true
            ? ThemeResourceHelper.ResolveBrush("MintGreenBrush", Windows.UI.Color.FromArgb(255, 155, 203, 154))
            : ThemeResourceHelper.ResolveBrush("MutedBlueGreyBrush", Windows.UI.Color.FromArgb(255, 199, 201, 216));

    public object ConvertBack(object value, Type targetType, object parameter, string language)
        => throw new NotSupportedException();
}
