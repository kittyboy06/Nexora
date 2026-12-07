using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Nexora.Desktop.Models;
using Nexora.Desktop.ViewModels;

namespace Nexora.Desktop.Views;

public sealed partial class TasksView : UserControl
{
    public TasksView()
    {
        InitializeComponent();
    }

    private void OpenTaskFromHistory_Click(object sender, RoutedEventArgs e)
    {
        if (DataContext is MainViewModel vm && sender is FrameworkElement el && el.DataContext is AgentTask task)
        {
            _ = vm.OpenTaskFromHistoryCommand.ExecuteAsync(task);
        }
    }
}
