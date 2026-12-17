pub mod config;
pub mod db;
pub mod error;
pub mod logging;
pub mod paths;
pub mod permissions;
pub mod sandbox;
pub mod vault;
pub mod vision;

pub use config::AppConfig;
pub use db::Database;
pub use error::{ErrorPayload, NexoraError, Result};
pub use logging::scrub_secrets;
pub use paths::AppPaths;
pub use permissions::{DefaultPermissionPolicy, PermissionAuthority, PermissionDecision, RiskTier};
pub use sandbox::{OsProcessSandbox, ProcessSandbox, SandboxLimits, SandboxedChild};
pub use vault::{EncryptedFileVault, SecretVault};
pub use vision::{OsDesktopVision, ScreenCapture, ScreenFrame, UiElement, UiTree};
