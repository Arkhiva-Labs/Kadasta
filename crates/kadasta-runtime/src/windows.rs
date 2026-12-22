//! Windows ownership/transport primitives. Handles are RAII-owned; browsers start
//! suspended and enter a kill-on-close job before any child can escape ownership.
use std::{
    ffi::OsStr,
    fs::{File, OpenOptions},
    io::{self, Read, Write},
    mem::{size_of, zeroed},
    os::windows::{ffi::OsStrExt, fs::OpenOptionsExt},
    path::Path,
    ptr::{null, null_mut},
    sync::Arc,
};
use windows_sys::Win32::{
    Foundation::*,
    Security::{Authorization::*, Cryptography::*, *},
    Storage::FileSystem::*,
    System::{IO::*, JobObjects::*, Pipes::*, Threading::*},
};

fn wide(value: impl AsRef<OsStr>) -> Vec<u16> {
    value.as_ref().encode_wide().chain(Some(0)).collect()
}
fn check(ok: i32) -> io::Result<()> {
    if ok == 0 {
        Err(io::Error::last_os_error())
    } else {
        Ok(())
    }
}
pub struct Handle(pub HANDLE);
impl Drop for Handle {
    fn drop(&mut self) {
        unsafe {
            CloseHandle(self.0);
        }
    }
}
// A HANDLE may be moved between threads; it is never accessed after its owner drops.
unsafe impl Send for Handle {}
// Windows kernel handles support concurrent calls. Each I/O uses its own event
// and OVERLAPPED storage, retained until the kernel reports completion.
unsafe impl Sync for Handle {}

pub fn random_id() -> io::Result<String> {
    let mut bytes = [0; 32];
    let status = unsafe {
        BCryptGenRandom(
            null_mut(),
            bytes.as_mut_ptr(),
            bytes.len() as u32,
            BCRYPT_USE_SYSTEM_PREFERRED_RNG,
        )
    };
    if status < 0 {
        return Err(io::Error::other("System RNG failed"));
    }
    Ok(bytes.iter().map(|b| format!("{b:02x}")).collect())
}

struct Security(PSECURITY_DESCRIPTOR);
impl Security {
    fn current_user() -> io::Result<Self> {
        unsafe {
            let mut token = null_mut();
            check(OpenProcessToken(
                GetCurrentProcess(),
                TOKEN_QUERY,
                &mut token,
            ))?;
            let token = Handle(token);
            let mut needed = 0;
            GetTokenInformation(token.0, TokenUser, null_mut(), 0, &mut needed);
            let mut buffer = vec![0usize; (needed as usize).div_ceil(size_of::<usize>())];
            check(GetTokenInformation(
                token.0,
                TokenUser,
                buffer.as_mut_ptr().cast(),
                needed,
                &mut needed,
            ))?;
            let user = &*(buffer.as_ptr().cast::<TOKEN_USER>());
            let mut sid = null_mut();
            check(ConvertSidToStringSidW(user.User.Sid, &mut sid))?;
            let mut length = 0;
            while *sid.add(length) != 0 {
                length += 1;
            }
            let sid_text = String::from_utf16_lossy(std::slice::from_raw_parts(sid, length));
            LocalFree(sid.cast());
            let sddl = wide(format!("D:P(A;OICI;GA;;;SY)(A;OICI;GA;;;{sid_text})"));
            let mut descriptor = null_mut();
            check(ConvertStringSecurityDescriptorToSecurityDescriptorW(
                sddl.as_ptr(),
                1,
                &mut descriptor,
                null_mut(),
            ))?;
            Ok(Self(descriptor))
        }
    }
}
impl Drop for Security {
    fn drop(&mut self) {
        unsafe {
            LocalFree(self.0);
        }
    }
}

pub fn private_directory(path: &Path) -> io::Result<()> {
    let descriptor = Security::current_user()?;
    unsafe {
        check(SetFileSecurityW(
            wide(path).as_ptr(),
            DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION,
            descriptor.0,
        ))
    }
}

pub fn exclusive_file(path: &Path) -> io::Result<File> {
    OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .share_mode(0)
        .open(path)
}

pub fn ensure_profile_closed(path: &Path) -> io::Result<()> {
    match OpenOptions::new()
        .read(true)
        .write(true)
        .share_mode(0)
        .open(path.join("parent.lock"))
    {
        Ok(_) => Ok(()),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(e),
    }
}

#[derive(Clone)]
pub struct PipeStream(Arc<Handle>, Option<u32>);

fn overlapped() -> io::Result<(Handle, OVERLAPPED)> {
    let event = unsafe { CreateEventW(null(), 1, 0, null()) };
    if event.is_null() {
        return Err(io::Error::last_os_error());
    }
    let event = Handle(event);
    let mut operation: OVERLAPPED = unsafe { zeroed() };
    operation.hEvent = event.0;
    Ok((event, operation))
}

impl PipeStream {
    pub fn open(name: &str) -> io::Result<Self> {
        let handle = unsafe {
            CreateFileW(
                wide(name).as_ptr(),
                GENERIC_READ | GENERIC_WRITE,
                0,
                null(),
                OPEN_EXISTING,
                FILE_FLAG_OVERLAPPED | SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION,
                null_mut(),
            )
        };
        if handle == INVALID_HANDLE_VALUE {
            return Err(io::Error::last_os_error());
        }
        Ok(Self(Arc::new(Handle(handle)), None))
    }
    pub fn with_timeout(mut self, timeout_ms: u32) -> Self {
        self.1 = Some(timeout_ms);
        self
    }
}
impl Read for PipeStream {
    fn read(&mut self, bytes: &mut [u8]) -> io::Result<usize> {
        if bytes.is_empty() {
            return Ok(0);
        }
        let (_event, mut operation) = overlapped()?;
        let mut count = 0;
        let result = unsafe {
            ReadFile(
                self.0.0,
                bytes.as_mut_ptr(),
                bytes.len().min(u32::MAX as usize) as u32,
                null_mut(),
                &mut operation,
            )
        };
        if result == 0 {
            let error = unsafe { GetLastError() };
            if error == ERROR_BROKEN_PIPE {
                return Ok(0);
            }
            if error != ERROR_IO_PENDING {
                return Err(io::Error::from_raw_os_error(error as i32));
            }
        }
        let wait = unsafe { WaitForSingleObject(operation.hEvent, self.1.unwrap_or(INFINITE)) };
        if wait == WAIT_TIMEOUT {
            unsafe {
                let _ = CancelIoEx(self.0.0, &operation);
                let _ = GetOverlappedResult(self.0.0, &operation, &mut count, 1);
            }
            return Err(io::Error::new(
                io::ErrorKind::TimedOut,
                "Pipe read timed out",
            ));
        }
        if wait != WAIT_OBJECT_0
            || unsafe { GetOverlappedResult(self.0.0, &operation, &mut count, 1) } == 0
        {
            let error = unsafe { GetLastError() };
            if error == ERROR_BROKEN_PIPE {
                return Ok(0);
            }
            return Err(io::Error::from_raw_os_error(error as i32));
        }
        Ok(count as usize)
    }
}
impl Write for PipeStream {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        let (_event, mut operation) = overlapped()?;
        let mut count = 0;
        let result = unsafe {
            WriteFile(
                self.0.0,
                bytes.as_ptr(),
                bytes.len().min(u32::MAX as usize) as u32,
                null_mut(),
                &mut operation,
            )
        };
        if result == 0 && unsafe { GetLastError() } != ERROR_IO_PENDING {
            return Err(io::Error::last_os_error());
        }
        let wait = unsafe { WaitForSingleObject(operation.hEvent, self.1.unwrap_or(INFINITE)) };
        if wait == WAIT_TIMEOUT {
            unsafe {
                let _ = CancelIoEx(self.0.0, &operation);
                let _ = GetOverlappedResult(self.0.0, &operation, &mut count, 1);
            }
            return Err(io::Error::new(
                io::ErrorKind::TimedOut,
                "Pipe write timed out",
            ));
        }
        if wait != WAIT_OBJECT_0 {
            return Err(io::Error::other("Pipe write wait failed"));
        }
        unsafe {
            check(GetOverlappedResult(self.0.0, &operation, &mut count, 1))?;
        }
        Ok(count as usize)
    }
    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

pub struct Pipe(PipeStream);
impl Pipe {
    pub fn create(name: &str) -> io::Result<Self> {
        let descriptor = Security::current_user()?;
        let attributes = SECURITY_ATTRIBUTES {
            nLength: size_of::<SECURITY_ATTRIBUTES>() as u32,
            lpSecurityDescriptor: descriptor.0,
            bInheritHandle: 0,
        };
        let handle = unsafe {
            CreateNamedPipeW(
                wide(name).as_ptr(),
                PIPE_ACCESS_DUPLEX | FILE_FLAG_FIRST_PIPE_INSTANCE | FILE_FLAG_OVERLAPPED,
                PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
                1,
                65540,
                65540,
                0,
                &attributes,
            )
        };
        if handle == INVALID_HANDLE_VALUE {
            return Err(io::Error::last_os_error());
        }
        Ok(Self(PipeStream(Arc::new(Handle(handle)), None)))
    }
    pub fn connect(self) -> io::Result<(PipeStream, u32)> {
        let handle = self.0.0.0;
        let (_event, mut operation) = overlapped()?;
        if unsafe { ConnectNamedPipe(handle, &mut operation) } == 0 {
            match unsafe { GetLastError() } {
                ERROR_PIPE_CONNECTED => {}
                ERROR_IO_PENDING => {
                    const CONNECT_TIMEOUT_MS: u32 = 30_000;
                    let wait = unsafe { WaitForSingleObject(operation.hEvent, CONNECT_TIMEOUT_MS) };
                    if wait == WAIT_TIMEOUT {
                        unsafe {
                            // Cancellation is asynchronous. Drain the completion before
                            // `operation` (and its event) can be dropped.
                            let _ = CancelIoEx(handle, &operation);
                            let mut count = 0;
                            let _ = GetOverlappedResult(handle, &operation, &mut count, 1);
                        }
                        return Err(io::Error::new(
                            io::ErrorKind::TimedOut,
                            "Named pipe connection timed out",
                        ));
                    }
                    if wait != WAIT_OBJECT_0 {
                        let error = if wait == WAIT_FAILED {
                            io::Error::last_os_error()
                        } else {
                            io::Error::other("Named pipe connection wait failed")
                        };
                        unsafe {
                            // Ensure no pending overlapped operation outlives its storage even
                            // when the wait itself fails.
                            let _ = CancelIoEx(handle, &operation);
                            let mut count = 0;
                            let _ = GetOverlappedResult(handle, &operation, &mut count, 1);
                        }
                        return Err(error);
                    }
                    let mut count = 0;
                    unsafe {
                        check(GetOverlappedResult(handle, &operation, &mut count, 1))?;
                    }
                }
                error => return Err(io::Error::from_raw_os_error(error as i32)),
            }
        }
        let mut pid = 0;
        unsafe {
            check(GetNamedPipeClientProcessId(handle, &mut pid))?;
        }
        Ok((self.0, pid))
    }
}

pub struct Job(Handle);
impl Job {
    pub fn new() -> io::Result<Self> {
        let handle = unsafe { CreateJobObjectW(null(), null()) };
        if handle.is_null() {
            return Err(io::Error::last_os_error());
        }
        let job = Self(Handle(handle));
        let mut limits: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = unsafe { zeroed() };
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        unsafe {
            check(SetInformationJobObject(
                handle,
                JobObjectExtendedLimitInformation,
                (&limits as *const JOBOBJECT_EXTENDED_LIMIT_INFORMATION).cast(),
                size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
            ))?;
        }
        Ok(job)
    }
    pub fn contains(&self, pid: u32, image: &Path) -> io::Result<()> {
        unsafe {
            let process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
            if process.is_null() {
                return Err(io::Error::last_os_error());
            }
            let process = Handle(process);
            let mut contained = 0;
            check(IsProcessInJob(process.0, self.0.0, &mut contained))?;
            let mut name = vec![0; 32768];
            let mut length = name.len() as u32;
            check(QueryFullProcessImageNameW(
                process.0,
                0,
                name.as_mut_ptr(),
                &mut length,
            ))?;
            let actual =
                std::path::PathBuf::from(String::from_utf16_lossy(&name[..length as usize]));
            if contained == 0 || actual.canonicalize()? != image.canonicalize()? {
                return Err(io::Error::other(
                    "Process is outside the assigned job/image",
                ));
            }
        }
        Ok(())
    }
    pub fn active(&self) -> io::Result<u32> {
        let mut info: JOBOBJECT_BASIC_ACCOUNTING_INFORMATION = unsafe { zeroed() };
        unsafe {
            check(QueryInformationJobObject(
                self.0.0,
                JobObjectBasicAccountingInformation,
                (&mut info as *mut JOBOBJECT_BASIC_ACCOUNTING_INFORMATION).cast(),
                size_of::<JOBOBJECT_BASIC_ACCOUNTING_INFORMATION>() as u32,
                null_mut(),
            ))?;
        }
        Ok(info.ActiveProcesses)
    }
    pub fn stop(&self) -> io::Result<()> {
        unsafe { check(TerminateJobObject(self.0.0, 0)) }
    }
    pub fn launch(&self, executable: &Path, args: &[String], headless: bool) -> io::Result<u32> {
        let mut command = wide(
            std::iter::once(executable.as_os_str().to_string_lossy().into_owned())
                .chain(args.iter().cloned())
                .map(|a| quote(&a))
                .collect::<Vec<_>>()
                .join(" "),
        );
        let mut environment = std::collections::BTreeMap::new();
        for key in [
            "SystemRoot",
            "WINDIR",
            "TEMP",
            "TMP",
            "APPDATA",
            "LOCALAPPDATA",
            "USERPROFILE",
            "HOMEDRIVE",
            "HOMEPATH",
        ] {
            if let Some(value) = std::env::var_os(key) {
                environment.insert(key.to_string(), value.to_string_lossy().into_owned());
            }
        }
        if headless {
            environment.insert("MOZ_HEADLESS".into(), "1".into());
        }
        let mut block: Vec<u16> = environment
            .into_iter()
            .flat_map(|(k, v)| wide(format!("{k}={v}")))
            .collect();
        block.push(0);
        let mut startup: STARTUPINFOW = unsafe { zeroed() };
        startup.cb = size_of::<STARTUPINFOW>() as u32;
        let mut info: PROCESS_INFORMATION = unsafe { zeroed() };
        unsafe {
            check(CreateProcessW(
                wide(executable).as_ptr(),
                command.as_mut_ptr(),
                null(),
                null(),
                0,
                CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT,
                block.as_ptr().cast(),
                wide(executable.parent().unwrap()).as_ptr(),
                &startup,
                &mut info,
            ))?;
            let process = Handle(info.hProcess);
            let thread = Handle(info.hThread);
            if AssignProcessToJobObject(self.0.0, process.0) == 0 {
                TerminateProcess(process.0, 1);
                return Err(io::Error::last_os_error());
            }
            if ResumeThread(thread.0) == u32::MAX {
                TerminateProcess(process.0, 1);
                return Err(io::Error::last_os_error());
            }
        }
        Ok(info.dwProcessId)
    }
}

fn quote(value: &str) -> String {
    let mut output = String::from("\"");
    let mut slashes = 0;
    for ch in value.chars() {
        if ch == '\\' {
            slashes += 1;
            continue;
        }
        if ch == '"' {
            output.push_str(&"\\".repeat(slashes * 2 + 1));
        } else {
            output.push_str(&"\\".repeat(slashes));
        }
        slashes = 0;
        output.push(ch);
    }
    output.push_str(&"\\".repeat(slashes * 2));
    output.push('"');
    output
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn duplex_pipe_can_reply_while_its_reader_is_waiting() {
        use kadasta_protocol::{read_frame, write_frame};
        use std::{sync::mpsc, thread, time::Duration};
        let name = format!(r"\\.\pipe\kadasta-test-{}", random_id().unwrap());
        let pipe = Pipe::create(&name).unwrap();
        let (done, result) = mpsc::channel();
        thread::spawn(move || {
            let (mut connection, client) = pipe.connect().unwrap();
            assert_eq!(client, std::process::id());
            let mut reader = connection.clone();
            thread::spawn(move || {
                done.send(read_frame(&mut reader).unwrap().unwrap())
                    .unwrap();
            });
            thread::sleep(Duration::from_millis(30));
            write_frame(&mut connection, b"ready").unwrap();
        });
        thread::spawn(move || {
            let mut client = PipeStream::open(&name).unwrap();
            assert_eq!(read_frame(&mut client).unwrap().unwrap(), b"ready");
            write_frame(&mut client, b"acknowledged").unwrap();
        });
        assert_eq!(
            result.recv_timeout(Duration::from_secs(3)).unwrap(),
            b"acknowledged"
        );
    }

    #[test]
    fn agent_timeout_is_opt_in_and_aborts_silent_peer() {
        use std::{thread, time::Duration};
        let name = format!(r"\\.\pipe\kadasta-timeout-{}", random_id().unwrap());
        let pipe = Pipe::create(&name).unwrap();
        let server = thread::spawn(move || {
            let (_stream, _) = pipe.connect().unwrap();
            thread::sleep(Duration::from_millis(250));
        });
        let mut client = PipeStream::open(&name).unwrap().with_timeout(50);
        let mut byte = [0u8; 1];
        let error = client.read(&mut byte).unwrap_err();
        assert_eq!(error.kind(), io::ErrorKind::TimedOut);
        server.join().unwrap();
    }
    #[test]
    fn windows_arguments_preserve_spaces_quotes_and_trailing_slashes() {
        assert_eq!(quote("a b"), "\"a b\"");
        assert_eq!(quote("a\"b"), "\"a\\\"b\"");
        assert_eq!(quote("C:\\a b\\"), "\"C:\\a b\\\\\"");
    }
}
