using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Nexora.Desktop.Services;
using Nexora.Desktop.ViewModels;

namespace Nexora.Desktop.Views;

public sealed partial class SettingsView : UserControl
{
    public SettingsView()
    {
        InitializeComponent();
    }

    private void OpenCompanion_Click(object sender, RoutedEventArgs e)
        => App.ShowCompanionWindow();

    private async void BrowseModelsDir_Click(object sender, RoutedEventArgs e)
    {
        var path = await FolderPickerHelper.PickFolderAsync(App.MainWindowInstance);
        if (!string.IsNullOrWhiteSpace(path) && DataContext is MainViewModel vm)
        {
            vm.Models.ModelsDir = path;
            await vm.Models.ApplyModelsDirectoryCommand.ExecuteAsync(null);
        }
    }
}
