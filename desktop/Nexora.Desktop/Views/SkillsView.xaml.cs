using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Nexora.Desktop.Services;
using Nexora.Desktop.ViewModels;

namespace Nexora.Desktop.Views;

public sealed partial class SkillsView : UserControl
{
    public SkillsView()
    {
        InitializeComponent();
    }

    private async void BrowseSkillFolder_Click(object sender, RoutedEventArgs e)
    {
        var path = await FolderPickerHelper.PickFolderAsync(App.MainWindowInstance);
        if (!string.IsNullOrWhiteSpace(path) && DataContext is MainViewModel vm)
        {
            vm.Skills.ImportFolderPath = path;
        }
    }
}
