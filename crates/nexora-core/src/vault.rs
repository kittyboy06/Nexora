use std::collections::HashMap;
use std::num::NonZeroU32;
use std::path::{Path, PathBuf};

use ring::aead::{AES_256_GCM, Aad, LessSafeKey, Nonce, UnboundKey};
use ring::pbkdf2;
use ring::rand::{SecureRandom, SystemRandom};
use serde::{Deserialize, Serialize};

use crate::{NexoraError, Result};

const SALT_LEN: usize = 16;
const NONCE_LEN: usize = 12;
const PBKDF2_ITERS: u32 = 100_000;

/// Cross-platform secret storage interface (used by MCP servers and API integrations).
pub trait SecretVault: Send + Sync {
    fn set_secret(&self, key: &str, value: &str) -> Result<()>;
    fn get_secret(&self, key: &str) -> Result<Option<String>>;
    fn delete_secret(&self, key: &str) -> Result<bool>;
    fn list_keys(&self) -> Result<Vec<String>>;
}

#[derive(Serialize, Deserialize)]
struct EncryptedVaultFile {
    salt: Vec<u8>,
    nonce: Vec<u8>,
    ciphertext: Vec<u8>,
}

/// AES-256-GCM encrypted local vault backed by PBKDF2-HMAC-SHA256 key derivation.
pub struct EncryptedFileVault {
    path: PathBuf,
    master_secret: String,
    rng: SystemRandom,
}

impl EncryptedFileVault {
    pub fn new(path: impl AsRef<Path>, master_secret: impl Into<String>) -> Self {
        Self {
            path: path.as_ref().to_path_buf(),
            master_secret: master_secret.into(),
            rng: SystemRandom::new(),
        }
    }

    fn derive_key(&self, salt: &[u8]) -> Result<LessSafeKey> {
        let mut key_bytes = [0u8; 32];
        pbkdf2::derive(
            pbkdf2::PBKDF2_HMAC_SHA256,
            NonZeroU32::new(PBKDF2_ITERS).expect("non-zero iterations"),
            salt,
            self.master_secret.as_bytes(),
            &mut key_bytes,
        );
        let unbound = UnboundKey::new(&AES_256_GCM, &key_bytes)
            .map_err(|_| NexoraError::Config("Failed to initialize AES-256-GCM key".into()))?;
        Ok(LessSafeKey::new(unbound))
    }

    fn load_map(&self) -> Result<HashMap<String, String>> {
        if !self.path.exists() {
            return Ok(HashMap::new());
        }
        let raw = std::fs::read(&self.path)?;
        let file: EncryptedVaultFile = serde_json::from_slice(&raw)?;
        if file.nonce.len() != NONCE_LEN {
            return Err(NexoraError::Config("Invalid vault nonce length".into()));
        }

        let key = self.derive_key(&file.salt)?;
        let nonce = Nonce::try_assume_unique_for_key(&file.nonce)
            .map_err(|_| NexoraError::Config("Invalid vault nonce".into()))?;
        let mut buf = file.ciphertext;
        let plaintext = key
            .open_in_place(nonce, Aad::empty(), &mut buf)
            .map_err(|_| NexoraError::Config("Vault decryption failed (invalid master key or corrupted file)".into()))?;

        let map: HashMap<String, String> = serde_json::from_slice(plaintext)?;
        Ok(map)
    }

    fn save_map(&self, map: &HashMap<String, String>) -> Result<()> {
        if let Some(parent) = self.path.parent() {
            std::fs::create_dir_all(parent)?;
        }

        let mut salt = [0u8; SALT_LEN];
        let mut nonce_bytes = [0u8; NONCE_LEN];
        self.rng
            .fill(&mut salt)
            .map_err(|_| NexoraError::Config("CSPRNG failure".into()))?;
        self.rng
            .fill(&mut nonce_bytes)
            .map_err(|_| NexoraError::Config("CSPRNG failure".into()))?;

        let key = self.derive_key(&salt)?;
        let nonce = Nonce::assume_unique_for_key(nonce_bytes);
        let mut in_out = serde_json::to_vec(map)?;
        key.seal_in_place_append_tag(nonce, Aad::empty(), &mut in_out)
            .map_err(|_| NexoraError::Config("Vault encryption failed".into()))?;

        let payload = EncryptedVaultFile {
            salt: salt.to_vec(),
            nonce: nonce_bytes.to_vec(),
            ciphertext: in_out,
        };
        let serialized = serde_json::to_vec_pretty(&payload)?;
        std::fs::write(&self.path, serialized)?;
        Ok(())
    }
}

impl SecretVault for EncryptedFileVault {
    fn set_secret(&self, key: &str, value: &str) -> Result<()> {
        let mut map = self.load_map()?;
        map.insert(key.to_string(), value.to_string());
        self.save_map(&map)
    }

    fn get_secret(&self, key: &str) -> Result<Option<String>> {
        let map = self.load_map()?;
        Ok(map.get(key).cloned())
    }

    fn delete_secret(&self, key: &str) -> Result<bool> {
        let mut map = self.load_map()?;
        let removed = map.remove(key).is_some();
        if removed {
            self.save_map(&map)?;
        }
        Ok(removed)
    }

    fn list_keys(&self) -> Result<Vec<String>> {
        let map = self.load_map()?;
        let mut keys: Vec<String> = map.keys().cloned().collect();
        keys.sort();
        Ok(keys)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn encrypts_round_trips_and_rejects_wrong_key() {
        let path = std::env::temp_dir().join(format!("nexora_vault_{}.json", uuid::Uuid::new_v4()));
        let vault = EncryptedFileVault::new(&path, "super-secret-passphrase");
        vault.set_secret("OPENAI_API_KEY", "sk-test-123").unwrap();

        assert_eq!(
            vault.get_secret("OPENAI_API_KEY").unwrap().as_deref(),
            Some("sk-test-123")
        );
        assert_eq!(vault.list_keys().unwrap(), vec!["OPENAI_API_KEY"]);

        let wrong = EncryptedFileVault::new(&path, "wrong-passphrase");
        assert!(wrong.get_secret("OPENAI_API_KEY").is_err());

        assert!(vault.delete_secret("OPENAI_API_KEY").unwrap());
        assert_eq!(vault.get_secret("OPENAI_API_KEY").unwrap(), None);

        let _ = std::fs::remove_file(&path);
    }
}
