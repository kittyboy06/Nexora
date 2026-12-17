using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;

namespace Nexora.Desktop.Services;

public static class ObservableCollectionExtensions
{
    public static void ReplaceAll<T>(this ObservableCollection<T> target, IEnumerable<T>? items)
    {
        ArgumentNullException.ThrowIfNull(target);
        var snapshot = items == null ? new List<T>() : new List<T>(items);
        target.Clear();
        foreach (var item in snapshot)
        {
            target.Add(item);
        }
    }
}
