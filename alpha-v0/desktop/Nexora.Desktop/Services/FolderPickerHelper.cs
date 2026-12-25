using System;
using System.Threading.Tasks;
using Microsoft.UI.Xaml;
using Windows.Storage.Pickers;
using WinRT.Interop;

namespace Nexora.Desktop.Services;

/// <summary>
/// Opens a WinUI 3 native folder picker initialized with a host window handle.
/// </summary>
internal static class FolderPickerHelper
{
    public static async Task<string?> PickFolderAsync(Window? owner)
    {
        if (owner == null)
        {
            return null;
        }

        var picker = new FolderPicker
        {
            SuggestedStartLocation = PickerLocationId.ComputerFolder
        };
        picker.FileTypeFilter.Add("*");
        var hwnd = WindowNative.GetWindowHandle(owner);
        InitializeWithWindow.Initialize(picker, hwnd);
        var folder = await picker.PickSingleFolderAsync();
        return folder?.Path;
    }
}
