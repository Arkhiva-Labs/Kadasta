#![cfg_attr(windows, windows_subsystem = "windows")]

#[cfg(not(windows))]
fn main() {
    eprintln!("Kadasta launcher is Windows-only");
}

#[cfg(windows)]
mod windows_launcher {
    use serde_json::Value;
    use std::{
        env,
        ffi::OsStr,
        fs::{self, File, OpenOptions},
        io::{self, Read},
        os::windows::{ffi::OsStrExt, fs::MetadataExt, process::CommandExt},
        path::{Path, PathBuf},
        process::Command,
        time::{SystemTime, UNIX_EPOCH},
    };
    use windows_sys::Win32::{
        Foundation::HWND,
        Security::Cryptography::{
            BCRYPT_ALG_HANDLE, BCRYPT_HASH_HANDLE, BCRYPT_SHA256_ALGORITHM,
            BCryptCloseAlgorithmProvider, BCryptCreateHash, BCryptDestroyHash, BCryptFinishHash,
            BCryptHashData, BCryptOpenAlgorithmProvider,
        },
        UI::WindowsAndMessaging::{MB_ICONERROR, MB_OK, MessageBoxW},
    };

    const CREATE_NO_WINDOW: u32 = 0x08000000;
    const MAX_MANIFEST: u64 = 512 * 1024;

    fn invalid(message: impl Into<String>) -> io::Error {
        io::Error::other(message.into())
    }
    fn wide(value: impl AsRef<OsStr>) -> Vec<u16> {
        value.as_ref().encode_wide().chain(Some(0)).collect()
    }
    fn bounded(path: &Path, limit: u64) -> io::Result<Vec<u8>> {
        let mut file = File::open(path)?;
        let mut bytes = Vec::new();
        file.by_ref().take(limit + 1).read_to_end(&mut bytes)?;
        if bytes.len() as u64 > limit {
            return Err(invalid("Launcher metadata exceeds its bound"));
        }
        Ok(bytes)
    }
    fn confined(root: &Path, relative: &str) -> io::Result<PathBuf> {
        if relative.is_empty()
            || Path::new(relative).is_absolute()
            || relative.contains("..")
            || relative.contains(':')
        {
            return Err(invalid("Manifest path is not confined"));
        }
        let path = root.join(relative);
        let canonical_root = root.canonicalize()?;
        let canonical = path.canonicalize()?;
        if !canonical.starts_with(&canonical_root) {
            return Err(invalid("Manifest path escapes runtime"));
        }
        let mut cursor = path.as_path();
        while cursor.starts_with(root) {
            let metadata = fs::symlink_metadata(cursor)?;
            if metadata.file_attributes() & 0x400 != 0 {
                return Err(invalid("Manifest path is a reparse point"));
            }
            if cursor == root {
                break;
            }
            cursor = cursor
                .parent()
                .ok_or_else(|| invalid("Invalid manifest path"))?;
        }
        Ok(canonical)
    }
    fn hex_sha(value: &Value) -> io::Result<[u8; 32]> {
        let text = value
            .as_str()
            .ok_or_else(|| invalid("Manifest digest is not a string"))?;
        if text.len() != 64 {
            return Err(invalid("Manifest digest has invalid length"));
        }
        let mut out = [0u8; 32];
        for (index, pair) in text.as_bytes().chunks_exact(2).enumerate() {
            out[index] = (hex(pair[0])? << 4) | hex(pair[1])?;
        }
        Ok(out)
    }
    fn hex(value: u8) -> io::Result<u8> {
        match value {
            b'0'..=b'9' => Ok(value - b'0'),
            b'a'..=b'f' => Ok(value - b'a' + 10),
            b'A'..=b'F' => Ok(value - b'A' + 10),
            _ => Err(invalid("Manifest digest is not hexadecimal")),
        }
    }
    fn sha256(path: &Path) -> io::Result<[u8; 32]> {
        let mut input = File::open(path)?;
        unsafe {
            let mut algorithm: BCRYPT_ALG_HANDLE = std::ptr::null_mut();
            let status = BCryptOpenAlgorithmProvider(
                &mut algorithm,
                BCRYPT_SHA256_ALGORITHM,
                std::ptr::null(),
                0,
            );
            if status < 0 {
                return Err(invalid(format!("SHA-256 provider failed: {status}")));
            }
            let mut hash: BCRYPT_HASH_HANDLE = std::ptr::null_mut();
            let result = (|| -> io::Result<[u8; 32]> {
                let status = BCryptCreateHash(
                    algorithm,
                    &mut hash,
                    std::ptr::null_mut(),
                    0,
                    std::ptr::null_mut(),
                    0,
                    0,
                );
                if status < 0 {
                    return Err(invalid("SHA-256 hash creation failed"));
                }
                let mut buffer = [0u8; 64 * 1024];
                loop {
                    let count = input.read(&mut buffer)?;
                    if count == 0 {
                        break;
                    }
                    let status = BCryptHashData(hash, buffer.as_mut_ptr(), count as u32, 0);
                    if status < 0 {
                        return Err(invalid("SHA-256 hashing failed"));
                    }
                }
                let mut digest = [0u8; 32];
                let status = BCryptFinishHash(hash, digest.as_mut_ptr(), digest.len() as u32, 0);
                if status < 0 {
                    return Err(invalid("SHA-256 finalization failed"));
                }
                Ok(digest)
            })();
            if !hash.is_null() {
                BCryptDestroyHash(hash);
            }
            if !algorithm.is_null() {
                BCryptCloseAlgorithmProvider(algorithm, 0);
            }
            result
        }
    }
    fn verify_digest(path: &Path, expected: &Value) -> io::Result<()> {
        if sha256(path)? != hex_sha(expected)? {
            return Err(invalid(format!(
                "Manifest hash mismatch: {}",
                path.display()
            )));
        }
        Ok(())
    }
    fn verify_runtime(root: &Path) -> io::Result<()> {
        let manifest_path = confined(root, "kadasta/runtime.json")?;
        let manifest: Value = serde_json::from_slice(&bounded(&manifest_path, MAX_MANIFEST)?)
            .map_err(|_| invalid("Invalid runtime manifest"))?;
        let engine_name = manifest
            .get("engineExecutable")
            .and_then(Value::as_str)
            .ok_or_else(|| invalid("Manifest has no engine executable"))?;
        let engine = confined(root, engine_name)?;
        verify_digest(
            &engine,
            manifest
                .get("engineSha256")
                .or_else(|| manifest.get("firefoxSha256"))
                .ok_or_else(|| invalid("Manifest has no engine hash"))?,
        )?;
        let broker = confined(root, "kadasta/kadasta-core.exe")?;
        verify_digest(
            &broker,
            manifest
                .get("brokerSha256")
                .ok_or_else(|| invalid("Manifest has no broker hash"))?,
        )?;
        let manager = confined(root, "kadasta/kadasta-runtime.exe")?;
        verify_digest(
            &manager,
            manifest
                .get("runtimeManagerSha256")
                .ok_or_else(|| invalid("Manifest has no manager hash"))?,
        )?;
        let files = manifest
            .get("overlayFiles")
            .and_then(Value::as_object)
            .ok_or_else(|| invalid("Manifest has no overlay hashes"))?;
        if files.len() > 4096 {
            return Err(invalid("Manifest has too many overlay files"));
        }
        for (name, digest) in files {
            verify_digest(&confined(root, name)?, digest)?;
        }
        Ok(())
    }
    fn parse_args_from(
        root: &Path,
        args: &[std::ffi::OsString],
    ) -> io::Result<(PathBuf, String, bool)> {
        let mut session = root
            .parent()
            .and_then(Path::parent)
            .ok_or_else(|| invalid("Invalid runtime location"))?
            .join("work/runtime/default");
        let mut url = "about:blank".to_owned();
        let mut isolated = false;
        let mut seen_session = false;
        let mut seen_url = false;
        let mut index = 0;
        while index < args.len() {
            let key = args[index].to_string_lossy();
            index += 1;
            match key.as_ref() {
                "--isolated-worker" if !isolated => isolated = true,
                "--session" => {
                    if seen_session {
                        return Err(invalid("Duplicate --session"));
                    }
                    seen_session = true;
                    if index == args.len() {
                        return Err(invalid("--session requires an absolute path"));
                    }
                    session = PathBuf::from(&args[index]);
                    index += 1;
                }
                "--user-url" => {
                    if seen_url {
                        return Err(invalid("Duplicate --user-url"));
                    }
                    seen_url = true;
                    if index == args.len() {
                        return Err(invalid("--user-url requires HTTP(S) or about:blank"));
                    }
                    url = args[index].to_string_lossy().into_owned();
                    index += 1;
                }
                _ => return Err(invalid("Unknown or duplicate launcher argument")),
            }
        }
        if !session.is_absolute()
            || session
                .components()
                .any(|part| matches!(part, std::path::Component::ParentDir))
        {
            return Err(invalid("--session must be an absolute non-traversing path"));
        }
        if !(url == "about:blank" || url.starts_with("http://") || url.starts_with("https://"))
            || url.chars().any(|c| c.is_control() || c.is_whitespace())
        {
            return Err(invalid("--user-url must be HTTP(S) or about:blank"));
        }
        Ok((session, url, isolated))
    }
    fn parse_args(root: &Path) -> io::Result<(PathBuf, String, bool)> {
        let args: Vec<_> = env::args_os().skip(1).collect();
        parse_args_from(root, &args)
    }
    fn discover_installation(executable: &Path) -> io::Result<PathBuf> {
        let adjacent = executable
            .parent()
            .ok_or_else(|| invalid("Launcher has no parent"))?;
        if adjacent.join("kadasta/runtime.json").is_file() {
            return Ok(adjacent.to_path_buf());
        }
        let dist = adjacent.join("dist");
        let candidates = fs::read_dir(&dist)
            .ok()
            .into_iter()
            .flatten()
            .filter_map(Result::ok)
            .map(|entry| entry.path())
            .filter(|path| {
                path.file_name()
                    .and_then(OsStr::to_str)
                    .is_some_and(|name| name.starts_with("kadasta-win64-"))
                    && path.is_dir()
                    && path.join("kadasta/runtime.json").is_file()
            })
            .collect::<Vec<_>>();
        if candidates.len() == 1 {
            Ok(candidates[0].clone())
        } else {
            Err(invalid(
                "Could not uniquely discover the Kadasta installation",
            ))
        }
    }
    pub fn show_error(message: &str) {
        let text = wide(message);
        unsafe {
            MessageBoxW(
                0 as HWND,
                text.as_ptr(),
                wide("Kadasta").as_ptr(),
                MB_OK | MB_ICONERROR,
            );
        }
    }
    pub fn run() -> io::Result<()> {
        let executable = env::current_exe()?;
        let root = discover_installation(&executable)?;
        verify_runtime(&root)?;
        let (session, url, isolated) = parse_args(&root)?;
        let work = root
            .parent()
            .and_then(Path::parent)
            .ok_or_else(|| invalid("Invalid bundle workspace"))?
            .join("work");
        if !session.starts_with(&work) || session == work {
            return Err(invalid(
                "Session must be inside the portable bundle work directory",
            ));
        }
        fs::create_dir_all(work.join("runtime-logs"))?;
        let stamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos();
        let stem = format!("launcher-{}-{}", std::process::id(), stamp);
        let stdout = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(work.join("runtime-logs").join(format!("{stem}.stdout.log")))?;
        let stderr = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(work.join("runtime-logs").join(format!("{stem}.stderr.log")))?;
        let manager = root.join("kadasta/kadasta-runtime.exe");
        let mut command = Command::new(manager);
        command.args([
            "--installation",
            root.to_str()
                .ok_or_else(|| invalid("Non-Unicode installation path"))?,
            "--session",
            session
                .to_str()
                .ok_or_else(|| invalid("Non-Unicode session path"))?,
            "--user-url",
            &url,
        ]);
        if isolated {
            command.arg("--isolated-worker");
        }
        command
            .creation_flags(CREATE_NO_WINDOW)
            .stdout(stdout)
            .stderr(stderr);
        let mut child = command.spawn().map_err(|error| {
            invalid(format!(
                "Could not start Kadasta runtime ({error}). Logs: {}",
                work.join("runtime-logs").display()
            ))
        })?;
        let status = child.wait().map_err(|error| {
            invalid(format!(
                "Could not wait for Kadasta runtime ({error}). Logs: {}",
                work.join("runtime-logs").display()
            ))
        })?;
        if !status.success() {
            return Err(invalid(format!(
                "Kadasta runtime exited with {status}. Logs: {}",
                work.join("runtime-logs").display()
            )));
        }
        Ok(())
    }
    #[cfg(test)]
    mod tests {
        use super::*;
        #[test]
        fn sha256_matches_known_vector() {
            let path =
                env::temp_dir().join(format!("kadasta-launcher-test-{}", std::process::id()));
            fs::write(&path, b"abc").unwrap();
            assert_eq!(
                sha256(&path).unwrap(),
                hex_sha(&Value::String(
                    "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad".into()
                ))
                .unwrap()
            );
            let _ = fs::remove_file(path);
        }
        #[test]
        fn confined_rejects_parent_and_absolute_paths() {
            let root =
                env::temp_dir().join(format!("kadasta-launcher-root-{}", std::process::id()));
            fs::create_dir_all(&root).unwrap();
            assert!(confined(&root, "../escape").is_err());
            assert!(confined(&root, r"C:\escape").is_err());
            let _ = fs::remove_dir(root);
        }
        #[test]
        fn discovers_adjacent_installation_and_rejects_duplicate_options() {
            let root =
                env::temp_dir().join(format!("kadasta-launcher-layout-{}", std::process::id()));
            fs::create_dir_all(root.join("kadasta")).unwrap();
            fs::write(root.join("kadasta/runtime.json"), b"{}").unwrap();
            assert_eq!(
                discover_installation(&root.join("Kadasta.exe")).unwrap(),
                root
            );
            let args = vec![
                "--session".into(),
                "C:\\work\\a".into(),
                "--session".into(),
                "C:\\work\\b".into(),
            ];
            assert!(parse_args_from(&root, &args).is_err());
            fs::remove_file(root.join("kadasta/runtime.json")).unwrap();
            fs::remove_dir(root.join("kadasta")).unwrap();
            fs::remove_dir(root).unwrap();
        }
    }
}

#[cfg(windows)]
fn main() -> std::process::ExitCode {
    if let Err(error) = windows_launcher::run() {
        windows_launcher::show_error(&error.to_string());
        return std::process::ExitCode::FAILURE;
    }
    std::process::ExitCode::SUCCESS
}
