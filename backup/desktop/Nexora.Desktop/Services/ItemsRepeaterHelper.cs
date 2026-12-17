using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace Nexora.Desktop.Services;

/// <summary>
/// Ensures ItemsRepeater realized elements receive their item as DataContext when using classic {Binding} templates.
/// </summary>
public static class ItemsRepeaterHelper
{
    public static readonly DependencyProperty BindItemDataContextProperty =
        DependencyProperty.RegisterAttached(
            "BindItemDataContext",
            typeof(bool),
            typeof(ItemsRepeaterHelper),
            new PropertyMetadata(false, OnBindItemDataContextChanged));

    public static bool GetBindItemDataContext(DependencyObject obj) => (bool)obj.GetValue(BindItemDataContextProperty);
    public static void SetBindItemDataContext(DependencyObject obj, bool value) => obj.SetValue(BindItemDataContextProperty, value);

    private static void OnBindItemDataContextChanged(DependencyObject d, DependencyPropertyChangedEventArgs e)
    {
        if (d is not ItemsRepeater repeater)
        {
            return;
        }

        repeater.ElementPrepared -= OnElementPrepared;
        repeater.ElementClearing -= OnElementClearing;

        if (e.NewValue is true)
        {
            repeater.ElementPrepared += OnElementPrepared;
            repeater.ElementClearing += OnElementClearing;
        }
    }

    private static void OnElementPrepared(ItemsRepeater sender, ItemsRepeaterElementPreparedEventArgs args)
    {
        if (args.Element is FrameworkElement fe && sender.ItemsSourceView != null)
        {
            fe.DataContext = sender.ItemsSourceView.GetAt(args.Index);
        }
    }

    private static void OnElementClearing(ItemsRepeater sender, ItemsRepeaterElementClearingEventArgs args)
    {
        if (args.Element is FrameworkElement fe)
        {
            fe.DataContext = null;
        }
    }
}
