using Nexora.Desktop.Models;

namespace Nexora.Desktop.Services;

public interface IUiPreferencesService
{
    AppThemeMode LoadThemeMode();
    void SaveThemeMode(AppThemeMode mode);
}
