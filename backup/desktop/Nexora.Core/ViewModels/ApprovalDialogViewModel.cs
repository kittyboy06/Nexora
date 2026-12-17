using System;
using System.Threading.Tasks;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Nexora.Desktop.Models;
using Nexora.Desktop.Services;

namespace Nexora.Desktop.ViewModels;

public partial class ApprovalDialogViewModel : ObservableObject
{
    private readonly ITaskApi _apiClient;

    [ObservableProperty]
    private ActionApproval? _approval;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(CanDecide))]
    private bool _isDeciding;

    [ObservableProperty]
    private string? _errorMessage;

    public bool CanDecide => !IsDeciding;

    public event Action<AgentTask>? DecisionCompleted;

    public ApprovalDialogViewModel(ITaskApi apiClient)
    {
        _apiClient = apiClient ?? throw new ArgumentNullException(nameof(apiClient));
    }

    public void SetApproval(ActionApproval approval)
    {
        Approval = approval;
        ErrorMessage = null;
    }

    [RelayCommand]
    private Task ApproveAsync() => DecideAsync(approved: true);

    [RelayCommand]
    private Task RejectAsync() => DecideAsync(approved: false);

    private async Task DecideAsync(bool approved)
    {
        if (Approval == null || IsDeciding)
        {
            return;
        }

        IsDeciding = true;
        ErrorMessage = null;
        try
        {
            var task = await _apiClient.DecideApprovalAsync(Approval.TaskId, Approval.ApprovalId, approved);
            Approval = null;
            DecisionCompleted?.Invoke(task);
        }
        catch (Exception ex)
        {
            ErrorMessage = $"Failed to register approval decision: {ex.Message}";
        }
        finally
        {
            IsDeciding = false;
        }
    }
}
