using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Nexora.Desktop.Models;
using Nexora.Desktop.ViewModels;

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

    private void DownloadsFlyout_Opening(object sender, object e)
    {
        if (DataContext is MainViewModel vm)
        {
            _ = vm.Models.RefreshDownloadsCommand.ExecuteAsync(null);
        }
    }

    private void OpenModelsFromFlyout_Click(object sender, RoutedEventArgs e)
    {
        DownloadsFlyout.Hide();
        if (DataContext is MainViewModel vm)
        {
            vm.ShowModelsViewCommand.Execute(null);
        }
    }

    private void CancelDownloadFromFlyout_Click(object sender, RoutedEventArgs e)
    {
        if (DataContext is MainViewModel vm
            && sender is FrameworkElement el
            && el.DataContext is ModelDownloadJobDto job)
        {
            _ = vm.Models.CancelDownloadCommand.ExecuteAsync(job);
        }
    }
}
