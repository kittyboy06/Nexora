using System.Collections.Specialized;
using Microsoft.UI.Input;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;
using Nexora.Desktop.ViewModels;
using Windows.System;
using Windows.UI.Core;

namespace Nexora.Desktop.Views;

public sealed partial class ChatView : UserControl
{
    private MainViewModel? _subscribedVm;

    public ChatView()
    {
        InitializeComponent();
        DataContextChanged += OnDataContextChanged;
        Unloaded += (_, _) => UnsubscribeVm();
    }

    private void OnDataContextChanged(FrameworkElement sender, DataContextChangedEventArgs args)
    {
        if (ReferenceEquals(_subscribedVm, args.NewValue))
        {
            return;
        }

        UnsubscribeVm();
        if (args.NewValue is MainViewModel vm)
        {
            _subscribedVm = vm;
            vm.Chat.Turns.CollectionChanged += OnTranscriptChanged;
            vm.Chat.Messages.CollectionChanged += OnMessagesChanged;
        }
    }

    private void UnsubscribeVm()
    {
        if (_subscribedVm == null)
        {
            return;
        }

        _subscribedVm.Chat.Turns.CollectionChanged -= OnTranscriptChanged;
        _subscribedVm.Chat.Messages.CollectionChanged -= OnMessagesChanged;
        _subscribedVm = null;
    }

    private void OnTranscriptChanged(object? sender, NotifyCollectionChangedEventArgs e)
        => ScrollToBottomIfAppropriate(force: true);

    private void OnMessagesChanged(object? sender, NotifyCollectionChangedEventArgs e)
    {
        if (_subscribedVm?.Chat.IsSending == true)
        {
            ScrollToBottomIfAppropriate(force: false);
        }
    }

    private void ScrollToBottomIfAppropriate(bool force)
    {
        if (ChatTranscriptScrollViewer == null)
        {
            return;
        }

        var nearBottom = force
            || ChatTranscriptScrollViewer.ScrollableHeight - ChatTranscriptScrollViewer.VerticalOffset <= 120;
        if (!nearBottom)
        {
            return;
        }

        DispatcherQueue.TryEnqueue(() =>
        {
            ChatTranscriptScrollViewer.ChangeView(null, ChatTranscriptScrollViewer.ScrollableHeight, null);
        });
    }

    private void ChatComposerBox_PreviewKeyDown(object sender, KeyRoutedEventArgs e)
    {
        if (e.Key != VirtualKey.Enter)
        {
            return;
        }

        var shiftState = InputKeyboardSource.GetKeyStateForCurrentThread(VirtualKey.Shift);
        if (shiftState.HasFlag(CoreVirtualKeyStates.Down))
        {
            return;
        }

        if (DataContext is MainViewModel vm && vm.Chat.SendMessageCommand.CanExecute(null))
        {
            vm.Chat.SendMessageCommand.Execute(null);
            e.Handled = true;
        }
    }
}
