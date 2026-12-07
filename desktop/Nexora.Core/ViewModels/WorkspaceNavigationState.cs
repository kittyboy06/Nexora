using CommunityToolkit.Mvvm.ComponentModel;

namespace Nexora.Desktop.ViewModels;

public enum WorkspaceSection
{
    Chat,
    Tasks,
    Skills,
    Mcp,
    GeneratedTools,
    Models,
    Settings
}

public enum ModelsTab { Installed, Download }
public enum SkillsTab { Installed, Discovery }
public enum McpTab { Servers, Add, Vault }
public enum ToolsTab { Catalog, Synthesis, Permissions, History }

/// <summary>
/// Centralizes main workspace section visibility and sub-tab active states.
/// </summary>
public sealed partial class WorkspaceNavigationState : ObservableObject
{
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsChatViewVisible))]
    [NotifyPropertyChangedFor(nameof(IsTasksViewVisible))]
    [NotifyPropertyChangedFor(nameof(IsSkillsViewVisible))]
    [NotifyPropertyChangedFor(nameof(IsMcpViewVisible))]
    [NotifyPropertyChangedFor(nameof(IsGeneratedToolsViewVisible))]
    [NotifyPropertyChangedFor(nameof(IsModelsViewVisible))]
    [NotifyPropertyChangedFor(nameof(IsSettingsViewVisible))]
    [NotifyPropertyChangedFor(nameof(IsChatHistoryVisible))]
    private WorkspaceSection _activeSection = WorkspaceSection.Chat;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsChatHistoryVisible))]
    private bool _isChatHistoryOpen = true;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsModelsInstalledTab))]
    [NotifyPropertyChangedFor(nameof(IsModelsDownloadTab))]
    private ModelsTab _activeModelsTab = ModelsTab.Installed;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsSkillsInstalledTab))]
    [NotifyPropertyChangedFor(nameof(IsSkillsDiscoveryTab))]
    private SkillsTab _activeSkillsTab = SkillsTab.Installed;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsMcpServersTab))]
    [NotifyPropertyChangedFor(nameof(IsMcpAddTab))]
    [NotifyPropertyChangedFor(nameof(IsMcpVaultTab))]
    private McpTab _activeMcpTab = McpTab.Servers;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsToolsCatalogTab))]
    [NotifyPropertyChangedFor(nameof(IsToolsSynthesisTab))]
    [NotifyPropertyChangedFor(nameof(IsToolsPermissionsTab))]
    [NotifyPropertyChangedFor(nameof(IsToolsHistoryTab))]
    private ToolsTab _activeToolsTab = ToolsTab.Catalog;

    public bool IsChatViewVisible => ActiveSection == WorkspaceSection.Chat;
    public bool IsTasksViewVisible => ActiveSection == WorkspaceSection.Tasks;
    public bool IsSkillsViewVisible => ActiveSection == WorkspaceSection.Skills;
    public bool IsMcpViewVisible => ActiveSection == WorkspaceSection.Mcp;
    public bool IsGeneratedToolsViewVisible => ActiveSection == WorkspaceSection.GeneratedTools;
    public bool IsModelsViewVisible => ActiveSection == WorkspaceSection.Models;
    public bool IsSettingsViewVisible => ActiveSection == WorkspaceSection.Settings;
    public bool IsChatHistoryVisible => IsChatViewVisible && IsChatHistoryOpen;

    public bool IsModelsInstalledTab => ActiveModelsTab == ModelsTab.Installed;
    public bool IsModelsDownloadTab => ActiveModelsTab == ModelsTab.Download;

    public bool IsSkillsInstalledTab => ActiveSkillsTab == SkillsTab.Installed;
    public bool IsSkillsDiscoveryTab => ActiveSkillsTab == SkillsTab.Discovery;

    public bool IsMcpServersTab => ActiveMcpTab == McpTab.Servers;
    public bool IsMcpAddTab => ActiveMcpTab == McpTab.Add;
    public bool IsMcpVaultTab => ActiveMcpTab == McpTab.Vault;

    public bool IsToolsCatalogTab => ActiveToolsTab == ToolsTab.Catalog;
    public bool IsToolsSynthesisTab => ActiveToolsTab == ToolsTab.Synthesis;
    public bool IsToolsPermissionsTab => ActiveToolsTab == ToolsTab.Permissions;
    public bool IsToolsHistoryTab => ActiveToolsTab == ToolsTab.History;
}
