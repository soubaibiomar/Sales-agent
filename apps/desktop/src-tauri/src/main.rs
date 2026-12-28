#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use keyring::Entry;

const SERVICE_NAME: &str = "ma.selia.commercial";
const ALLOWED_KEYS: [&str; 2] = ["salesai.refresh_token", "salesai.session"];

fn validate_key(key: &str) -> Result<(), String> {
    if ALLOWED_KEYS.contains(&key) {
        Ok(())
    } else {
        Err("Disallowed secure storage key.".to_string())
    }
}

#[tauri::command]
fn secure_storage_get(key: String) -> Result<Option<String>, String> {
    validate_key(&key)?;
    let entry = Entry::new(SERVICE_NAME, &key).map_err(|e| e.to_string())?;
    match entry.get_password() {
        Ok(val) => Ok(Some(val)),
        Err(keyring::Error::NoEntry) => Ok(None),
        Err(e) => Err(e.to_string()),
    }
}

#[tauri::command]
fn secure_storage_set(key: String, value: String) -> Result<(), String> {
    validate_key(&key)?;
    let entry = Entry::new(SERVICE_NAME, &key).map_err(|e| e.to_string())?;
    entry.set_password(&value).map_err(|e| e.to_string())
}

#[tauri::command]
fn secure_storage_remove(key: String) -> Result<(), String> {
    validate_key(&key)?;
    let entry = Entry::new(SERVICE_NAME, &key).map_err(|e| e.to_string())?;
    match entry.delete_credential() {
        Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
        Err(e) => Err(e.to_string()),
    }
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_notification::init())
        .invoke_handler(tauri::generate_handler![
            secure_storage_get,
            secure_storage_set,
            secure_storage_remove
        ])
        .run(tauri::generate_context!())
        .expect("error while running Selia desktop application");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_disallowed_key_rejected() {
        assert!(validate_key("arbitrary.key").is_err());
        assert!(validate_key("salesai.refresh_token").is_ok());
    }

    #[test]
    fn test_windows_credential_manager_persistence_and_deletion() {
        let test_key = "salesai.refresh_token";
        let test_val = "selia-synthetic-wincred-probe-token";
        // Clean any prior probe value, write, read back from OS Credential Manager, then delete
        let _ = secure_storage_remove(test_key.to_string());
        secure_storage_set(test_key.to_string(), test_val.to_string())
            .expect("Windows Credential Manager set must succeed");
        let got = secure_storage_get(test_key.to_string())
            .expect("Windows Credential Manager get must succeed");
        assert_eq!(got.as_deref(), Some(test_val));
        secure_storage_remove(test_key.to_string())
            .expect("Windows Credential Manager remove must succeed");
        let after = secure_storage_get(test_key.to_string())
            .expect("Windows Credential Manager get after delete must succeed");
        assert_eq!(after, None);
    }
}
