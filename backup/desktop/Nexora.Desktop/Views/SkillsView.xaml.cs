using System;
using CommunityToolkit.Mvvm.Input;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Nexora.Desktop.Models;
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

    private void InspectSkill_Click(object sender, RoutedEventArgs e)
        => ExecuteItemCommand<SkillSummaryDto>(sender, vm => vm.Skills.InspectSkillCommand);

    private void ToggleSkill_Click(object sender, RoutedEventArgs e)
        => ExecuteItemCommand<SkillSummaryDto>(sender, vm => vm.Skills.ToggleSkillCommand);

    private void DeleteSkill_Click(object sender, RoutedEventArgs e)
        => ExecuteItemCommand<SkillSummaryDto>(sender, vm => vm.Skills.DeleteSkillCommand);

    private void PreviewCandidate_Click(object sender, RoutedEventArgs e)
        => ExecuteItemCommand<SkillDiscoveryCandidateDto>(sender, vm => vm.Skills.PreviewCandidateCommand);

    private void PreviewReadme_Click(object sender, RoutedEventArgs e)
        => ExecuteItemCommand<SkillDiscoveryCandidateDto>(sender, vm => vm.Skills.PreviewReadmeCommand);

    private void InstallCandidate_Click(object sender, RoutedEventArgs e)
        => ExecuteItemCommand<SkillDiscoveryCandidateDto>(sender, vm => vm.Skills.InstallCandidateCommand);

    private void ExecuteItemCommand<T>(object sender, Func<MainViewModel, IAsyncRelayCommand<T>> commandSelector)
        where T : class
    {
        if (DataContext is MainViewModel vm && sender is FrameworkElement el && el.DataContext is T item)
        {
            _ = commandSelector(vm).ExecuteAsync(item);
        }
    }
}
