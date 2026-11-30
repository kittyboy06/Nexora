using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace Nexora.Desktop.Controls;

public sealed partial class ModularTopBar : UserControl
{
    public UIElement DragRegion => TitleBarDragRegion;

    public ModularTopBar()
    {
        this.InitializeComponent();
    }

    public void UpdateCaptionButtonsInset(double rightInsetDip)
    {
        if (rightInsetDip > 0)
        {
            CaptionButtonsSpacerColumn.Width = new GridLength(rightInsetDip);
        }
    }
}
