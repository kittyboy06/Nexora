using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Markup;
using Microsoft.UI.Xaml.Media;

namespace Nexora.Desktop.Controls;

[ContentProperty(Name = nameof(CardContent))]
public sealed partial class NeoBrutalCard : UserControl
{
    public static readonly DependencyProperty CardContentProperty =
        DependencyProperty.Register(nameof(CardContent), typeof(object), typeof(NeoBrutalCard), new PropertyMetadata(null));

    public static readonly DependencyProperty CardCornerRadiusProperty =
        DependencyProperty.Register(nameof(CardCornerRadius), typeof(CornerRadius), typeof(NeoBrutalCard), new PropertyMetadata(new CornerRadius(12)));

    public static readonly DependencyProperty CardPaddingProperty =
        DependencyProperty.Register(nameof(CardPadding), typeof(Thickness), typeof(NeoBrutalCard), new PropertyMetadata(new Thickness(16)));

    public static readonly DependencyProperty BorderWidthProperty =
        DependencyProperty.Register(nameof(BorderWidth), typeof(Thickness), typeof(NeoBrutalCard), new PropertyMetadata(new Thickness(2)));

    public static readonly DependencyProperty ShadowOffsetXProperty =
        DependencyProperty.Register(nameof(ShadowOffsetX), typeof(double), typeof(NeoBrutalCard), new PropertyMetadata(4.0));

    public static readonly DependencyProperty ShadowOffsetYProperty =
        DependencyProperty.Register(nameof(ShadowOffsetY), typeof(double), typeof(NeoBrutalCard), new PropertyMetadata(4.0));

    public static readonly DependencyProperty CardBackgroundProperty =
        DependencyProperty.Register(
            nameof(CardBackground),
            typeof(Brush),
            typeof(NeoBrutalCard),
            new PropertyMetadata(null, OnCardBackgroundChanged));

    public object? CardContent
    {
        get => GetValue(CardContentProperty);
        set => SetValue(CardContentProperty, value);
    }

    public CornerRadius CardCornerRadius
    {
        get => (CornerRadius)GetValue(CardCornerRadiusProperty);
        set => SetValue(CardCornerRadiusProperty, value);
    }

    public Thickness CardPadding
    {
        get => (Thickness)GetValue(CardPaddingProperty);
        set => SetValue(CardPaddingProperty, value);
    }

    public Thickness BorderWidth
    {
        get => (Thickness)GetValue(BorderWidthProperty);
        set => SetValue(BorderWidthProperty, value);
    }

    public double ShadowOffsetX
    {
        get => (double)GetValue(ShadowOffsetXProperty);
        set => SetValue(ShadowOffsetXProperty, value);
    }

    public double ShadowOffsetY
    {
        get => (double)GetValue(ShadowOffsetYProperty);
        set => SetValue(ShadowOffsetYProperty, value);
    }

    public Brush? CardBackground
    {
        get => (Brush?)GetValue(CardBackgroundProperty);
        set => SetValue(CardBackgroundProperty, value);
    }

    public NeoBrutalCard()
    {
        InitializeComponent();
    }

    private static void OnCardBackgroundChanged(DependencyObject d, DependencyPropertyChangedEventArgs e)
    {
        if (d is NeoBrutalCard card && e.NewValue is Brush brush)
        {
            card.SurfaceBorder.Background = brush;
        }
    }
}
