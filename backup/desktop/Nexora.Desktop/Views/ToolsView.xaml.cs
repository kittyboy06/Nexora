using System;
using CommunityToolkit.Mvvm.Input;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Nexora.Desktop.Models;
using Nexora.Desktop.ViewModels;

namespace Nexora.Desktop.Views;

public sealed partial class ToolsView : UserControl
{
    public ToolsView()
    {
        InitializeComponent();
    }

    private void CycleRegisteredToolRisk_Click(object sender, RoutedEventArgs e)
        => ExecuteItemCommand<CentralToolItemDto>(sender, vm => vm.GeneratedTools.CycleRegisteredToolRiskCommand);

    private void ToggleRegisteredTool_Click(object sender, RoutedEventArgs e)
        => ExecuteItemCommand<CentralToolItemDto>(sender, vm => vm.GeneratedTools.ToggleRegisteredToolCommand);

    private void ToggleToolEnabled_Click(object sender, RoutedEventArgs e)
        => ExecuteItemCommand<GeneratedToolRecordDto>(sender, vm => vm.GeneratedTools.ToggleToolEnabledCommand);

    private void DeleteTool_Click(object sender, RoutedEventArgs e)
        => ExecuteItemCommand<GeneratedToolRecordDto>(sender, vm => vm.GeneratedTools.DeleteToolCommand);

    private void ExecuteItemCommand<T>(object sender, Func<MainViewModel, IAsyncRelayCommand<T>> commandSelector)
        where T : class
    {
        if (DataContext is MainViewModel vm && sender is FrameworkElement el && el.DataContext is T item)
        {
            _ = commandSelector(vm).ExecuteAsync(item);
        }
    }
}
