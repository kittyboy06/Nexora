using System;
using System.IO;
using System.Text.Json;
using Nexora.Desktop.Models;

namespace Nexora.Desktop.Services;

public sealed class FileUiPreferencesService : IUiPreferencesService
{
    private readonly string _settingsPath;

    public FileUiPreferencesService(string? settingsPath = null)
    {
        if (!string.IsNullOrWhiteSpace(settingsPath))
        {
            _settingsPath = settingsPath;
        }
        else
        {
            var localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            _settingsPath = Path.Combine(localAppData, "Nexora", "ui_settings.json");
        }
    }

    public AppThemeMode LoadThemeMode()
    {
        try
        {
            if (!File.Exists(_settingsPath))
            {
                return AppThemeMode.SystemDefault;
            }
            var json = File.ReadAllText(_settingsPath);
            var dto = JsonSerializer.Deserialize<UiSettingsDto>(json);
            if (dto != null && Enum.TryParse<AppThemeMode>(dto.ThemeMode, ignoreCase: true, out var parsed))
            {
                return parsed;
            }
        }
        catch
        {
            // Ignore malformed local settings file
        }
        return AppThemeMode.SystemDefault;
    }

    public void SaveThemeMode(AppThemeMode mode)
    {
        try
        {
            var dir = Path.GetDirectoryName(_settingsPath);
            if (!string.IsNullOrEmpty(dir))
            {
                Directory.CreateDirectory(dir);
            }
            var json = JsonSerializer.Serialize(new UiSettingsDto { ThemeMode = mode.ToString() });
            File.WriteAllText(_settingsPath, json);
        }
        catch
        {
            // Non-fatal persistence failure
        }
    }

    private sealed class UiSettingsDto
    {
        public string ThemeMode { get; set; } = nameof(AppThemeMode.SystemDefault);
    }
}
