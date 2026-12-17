using System;
using CommunityToolkit.Mvvm.Input;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Nexora.Desktop.Models;
using Nexora.Desktop.Services;
using Nexora.Desktop.ViewModels;

namespace Nexora.Desktop.Views;

public sealed partial class ModelsView : UserControl
{
    public ModelsView()
    {
        InitializeComponent();
    }

    private async void BrowseModelsDir_Click(object sender, RoutedEventArgs e)
    {
        var path = await FolderPickerHelper.PickFolderAsync(App.MainWindowInstance);
        if (!string.IsNullOrWhiteSpace(path) && DataContext is MainViewModel vm)
        {
            vm.Models.ModelsDir = path;
            await vm.Models.ApplyModelsDirectoryCommand.ExecuteAsync(null);
        }
    }

    private void ActivateModel_Click(object sender, RoutedEventArgs e)
        => ExecuteItemCommand<LocalModelItemDto>(sender, vm => vm.Models.ActivateModelCommand);

    private void DeleteModel_Click(object sender, RoutedEventArgs e)
        => ExecuteItemCommand<LocalModelItemDto>(sender, vm => vm.Models.DeleteModelCommand);

    private void DownloadHfFile_Click(object sender, RoutedEventArgs e)
        => ExecuteItemCommand<HuggingFaceFileEntryDto>(sender, vm => vm.Models.DownloadHfFileCommand);

    private void CancelDownload_Click(object sender, RoutedEventArgs e)
        => ExecuteItemCommand<ModelDownloadJobDto>(sender, vm => vm.Models.CancelDownloadCommand);

    private void ExecuteItemCommand<T>(object sender, Func<MainViewModel, IAsyncRelayCommand<T>> commandSelector)
        where T : class
    {
        if (DataContext is MainViewModel vm && sender is FrameworkElement el && el.DataContext is T item)
        {
            _ = commandSelector(vm).ExecuteAsync(item);
        }
    }
}
