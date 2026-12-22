use crate::{protocol::*, windows::*};
use kadasta_protocol::{read_frame, valid_id, write_frame};
use serde::{Deserialize, Serialize};
use std::{
    fs, io,
    os::windows::fs::MetadataExt,
    path::{Component, Path, PathBuf},
    sync::mpsc::{self, SyncSender},
    thread,
    time::{Duration, Instant},
};

fn invalid(message: &str) -> io::Error {
    io::Error::other(message)
}

#[path = "shared_runtime.rs"]
mod shared_runtime;
// std canonicalization returns extended-length Windows paths; Gecko's ProfD
// reports ordinary paths. Keep assignments and path comparisons in one form.
fn canonical(path: &Path) -> io::Result<PathBuf> {
    let value = path.canonicalize()?;
    let text = value.to_string_lossy();
    Ok(if let Some(unc) = text.strip_prefix(r"\\?\UNC\") {
        PathBuf::from(format!(r"\\{unc}"))
    } else {
        PathBuf::from(text.strip_prefix(r"\\?\").unwrap_or(&text))
    })
}

fn engine_executable(installation: &Path) -> io::Result<PathBuf> {
    let manifest: serde_json::Value =
        serde_json::from_slice(&fs::read(installation.join("kadasta/runtime.json"))?)
            .map_err(io::Error::other)?;
    let relative = manifest
        .get("engineExecutable")
        .and_then(serde_json::Value::as_str)
        .unwrap_or("firefox.exe");
    let path = Path::new(relative);
    if path.is_absolute()
        || path
            .components()
            .any(|component| component == Component::ParentDir)
    {
        return Err(invalid("Invalid engine executable manifest path"));
    }
    let path = installation.join(path);
    if !path.is_file() {
        return Err(invalid("Engine executable is missing"));
    }
    Ok(path)
}

fn host_args(
    installation: &Path,
    profile: &str,
    url: &str,
    headless: bool,
    role: Role,
) -> Vec<String> {
    let mut args = vec![
        "-app".into(),
        installation
            .join("browser/application.ini")
            .to_string_lossy()
            .into_owned(),
    ];
    if headless {
        args.push("-headless".into());
    }
    args.extend(["-no-remote".into(), "-profile".into(), profile.into()]);
    // A clean human profile must be allowed to resume its native SessionStore
    // windows. Worker and explicit user URLs retain the historical eager tab.
    if role == Role::Worker || url != "about:blank" {
        args.extend(["-new-window".into(), url.into()]);
    } else {
        // With -app, explicitly invoke the browser handler while letting it
        // use default startup arguments and restore the native session.
        args.push("-browser".into());
    }
    args
}

fn migrate_human_startup_pref(path: &Path) -> io::Result<()> {
    let mut bytes = fs::read(path)?;
    let old = b"user_pref(\"browser.startup.page\", 0);";
    let new = b"user_pref(\"browser.startup.page\", 3);";
    let mut offset = 0;
    while let Some(relative) = bytes[offset..].windows(old.len()).position(|w| w == old) {
        let start = offset + relative;
        let at_line_start = start == 0 || bytes[start - 1] == b'\n';
        let end = start + old.len();
        let at_line_end = end == bytes.len() || bytes[end] == b'\r' || bytes[end] == b'\n';
        if at_line_start && at_line_end {
            bytes[start..end].copy_from_slice(new);
            fs::write(path, &bytes)?;
            break;
        }
        offset = end;
    }
    Ok(())
}

fn generated_user_prefs(role: Role) -> String {
    let startup_page = if role == Role::User { 3 } else { 0 };
    format!(
        concat!(
            "user_pref(\"browser.shell.checkDefaultBrowser\", false);\n",
            "user_pref(\"browser.aboutwelcome.enabled\", false);\n",
            "user_pref(\"browser.startup.homepage_override.mstone\", \"ignore\");\n",
            "user_pref(\"browser.startup.page\", {startup_page});\n",
            "user_pref(\"datareporting.policy.dataSubmissionEnabled\", false);\n",
            "user_pref(\"browser.tabs.warnOnClose\", false);\n"
        ),
        startup_page = startup_page
    )
}
fn json<T: Serialize>(value: &T) -> io::Result<Vec<u8>> {
    serde_json::to_vec(value).map_err(io::Error::other)
}
fn write_json(path: &Path, value: &impl Serialize) -> io::Result<()> {
    let tmp = path.with_extension("json.tmp");
    fs::write(&tmp, json(value)?)?;
    fs::rename(tmp, path)
}

struct ReportFile {
    path: PathBuf,
    previous: Option<Vec<u8>>,
}

impl ReportFile {
    fn new(path: PathBuf) -> Self {
        Self {
            path,
            previous: None,
        }
    }
    fn write(&mut self, value: &impl Serialize) -> io::Result<bool> {
        let bytes = json(value)?;
        if self.previous.as_ref() == Some(&bytes) {
            return Ok(false);
        }
        let tmp = self.path.with_extension("json.tmp");
        fs::write(&tmp, &bytes)?;
        fs::rename(tmp, &self.path)?;
        self.previous = Some(bytes);
        Ok(true)
    }
}
fn no_reparse(path: &Path) -> io::Result<()> {
    for ancestor in path.ancestors() {
        if let Ok(info) = fs::symlink_metadata(ancestor) {
            if info.file_attributes() & 0x400 != 0 {
                return Err(invalid("Reparse points are not allowed in runtime paths"));
            }
        }
    }
    Ok(())
}

#[derive(Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct Registration {
    session_id: String,
    secret: String,
    hello: HostMessage,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct SessionMarker {
    stage: u32,
    profile_policy: String,
}

enum Event {
    Connected {
        role: Role,
        generation: u64,
        client_pid: u32,
        registration: Registration,
        output: SyncSender<ManagerMessage>,
    },
    Message(Role, u64, HostMessage),
    Disconnected(Role, u64),
}

fn serve(pipe: Pipe, role: Role, generation: u64, events: SyncSender<Event>) {
    thread::spawn(move || {
        let result = (|| -> io::Result<()> {
            let (mut file, client_pid) = pipe.connect()?;
            let payload =
                read_frame(&mut file)?.ok_or_else(|| invalid("Missing private registration"))?;
            let registration: Registration = serde_json::from_slice(&payload)?;
            let mut writer = file.clone();
            let (tx, rx) = mpsc::sync_channel(8);
            let failures = events.clone();
            thread::spawn(move || {
                for message in rx {
                    if json(&message)
                        .and_then(|bytes| write_frame(&mut writer, &bytes))
                        .is_err()
                    {
                        let _ = failures.send(Event::Disconnected(role, generation));
                        break;
                    }
                }
            });
            events
                .send(Event::Connected {
                    role,
                    generation,
                    client_pid,
                    registration,
                    output: tx,
                })
                .map_err(|_| invalid("Runtime stopped"))?;
            while let Some(bytes) = read_frame(&mut file)? {
                let message: HostMessage = serde_json::from_slice(&bytes)?;
                events
                    .send(Event::Message(role, generation, message))
                    .map_err(|_| invalid("Runtime stopped"))?;
            }
            Ok(())
        })();
        let _ = result;
        let _ = events.send(Event::Disconnected(role, generation));
    });
}

fn link(profile: &Path) -> io::Result<()> {
    no_reparse(profile)?;
    let config: LinkConfig =
        serde_json::from_slice(&fs::read(profile.join("kadasta-profile.json"))?)?;
    if config.stage != 1
        || config.profile != profile.to_string_lossy()
        || !config.pipe.starts_with(r"\\.\pipe\kadasta-")
    {
        return Err(invalid("Invalid engine-link assignment"));
    }
    let mut stdin = io::stdin().lock();
    let bytes = read_frame(&mut stdin)?.ok_or_else(|| invalid("Missing host hello"))?;
    let hello: HostMessage = serde_json::from_slice(&bytes)?;
    if !matches!(hello, HostMessage::Hello { .. }) {
        return Err(invalid("Hello must be first"));
    }
    let mut file = PipeStream::open(&config.pipe)?;
    write_frame(
        &mut file,
        &json(&Registration {
            session_id: config.session_id,
            secret: config.secret,
            hello,
        })?,
    )?;
    let mut writer = file.clone();
    drop(stdin);
    thread::spawn(move || {
        let mut stdin = io::stdin().lock();
        loop {
            let result = read_frame(&mut stdin)
                .and_then(|bytes| bytes.ok_or_else(|| invalid("Host closed")));
            let result = result.and_then(|bytes| {
                let message: HostMessage = serde_json::from_slice(&bytes)?;
                write_frame(&mut writer, &json(&message)?)
            });
            if result.is_err() {
                std::process::exit(0);
            }
        }
    });
    let mut stdout = io::stdout().lock();
    while let Some(bytes) = read_frame(&mut file)? {
        let message: ManagerMessage = serde_json::from_slice(&bytes)?;
        write_frame(&mut stdout, &json(&message)?)?;
    }
    Ok(())
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct HostState {
    role: Role,
    profile: String,
    headless: bool,
    state: String,
    launcher_pid: Option<u32>,
    generation: u64,
    host_pid: Option<u32>,
    link_pid: Option<u32>,
    host_boot_id: Option<String>,
    page_count: u32,
    monitor_present: bool,
    #[serde(skip)]
    job: Job,
    #[serde(skip)]
    config: LinkConfig,
    #[serde(skip)]
    output: Option<SyncSender<ManagerMessage>>,
    #[serde(skip)]
    last_task_status: Option<TaskStatus>,
    #[serde(skip)]
    pending_stop: Option<String>,
    #[serde(skip)]
    last_seen: Instant,
}

impl HostState {
    fn create(
        root: &Path,
        role: Role,
        headless: bool,
        session_id: &str,
        options: &Options,
        events: &SyncSender<Event>,
        eager: bool,
    ) -> io::Result<Self> {
        let installation = &options.installation;
        let monitor_smoke = role == Role::User && options.monitor_smoke;
        let url = if role == Role::User {
            &options.user_url
        } else {
            &options.worker_url
        };
        let name = match role {
            Role::User => "user-profile",
            Role::Worker => "worker-profile",
        };
        let profile = root.join(name);
        no_reparse(&profile)?;
        fs::create_dir_all(&profile)?;
        private_directory(&profile)?;
        ensure_profile_closed(&profile)?;
        let marker = profile.join("kadasta-profile.json");
        if marker.exists() {
            let previous: LinkConfig = serde_json::from_slice(&fs::read(&marker)?)?;
            if previous.stage != 1
                || previous.role != role
                || previous.profile != profile.to_string_lossy()
            {
                return Err(invalid("Refusing a foreign profile"));
            }
        } else if fs::read_dir(&profile)?.next().is_some() {
            return Err(invalid("Refusing to adopt an unmarked nonempty profile"));
        }
        let pipe_name = format!(r"\\.\pipe\kadasta-{}-{}", session_id, random_id()?);
        let config = LinkConfig {
            stage: 1,
            role,
            session_id: session_id.into(),
            pipe: pipe_name,
            secret: random_id()?,
            profile: profile.to_string_lossy().into_owned(),
            headless,
            monitor_smoke,
            monitor_cycle_smoke: role == Role::User && options.monitor_cycle_smoke,
            shared_profile: options.shared_profile && role == Role::User,
        };
        write_json(&marker, &config)?;
        let user_prefs = profile.join("user.js");
        if !user_prefs.exists() {
            fs::write(&user_prefs, generated_user_prefs(role))?;
        } else if role == Role::User {
            migrate_human_startup_pref(&user_prefs)?;
        }
        let job = Job::new()?;
        let mut host = Self {
            role,
            profile: config.profile.clone(),
            headless,
            state: "standby".into(),
            launcher_pid: None,
            generation: 0,
            host_pid: None,
            link_pid: None,
            host_boot_id: None,
            page_count: 0,
            monitor_present: false,
            job,
            config,
            output: None,
            last_task_status: None,
            pending_stop: None,
            last_seen: Instant::now(),
        };
        if eager {
            if let Err(error) = host.start(installation, url, events) {
                if role == Role::Worker {
                    host.state = "start_failed".into();
                    host.launcher_pid = None;
                } else {
                    return Err(error);
                }
            }
        }
        Ok(host)
    }
    fn in_startable_state(&self) -> bool {
        matches!(
            self.state.as_str(),
            "standby"
                | "start_failed"
                | "stopped_by_user"
                | "disconnected"
                | "unavailable"
                | "registration_failed"
                | "protocol_failed"
                | "closed"
                | "stopped"
        )
    }

    fn start(
        &mut self,
        installation: &Path,
        url: &str,
        events: &SyncSender<Event>,
    ) -> io::Result<()> {
        if !self.in_startable_state() || self.job.active()? != 0 {
            return Err(invalid("Worker is still stopping"));
        }
        self.generation = self.generation.wrapping_add(1);
        self.output = None;
        self.last_task_status = None;
        self.pending_stop = None;
        ensure_profile_closed(Path::new(&self.profile))?;
        self.job = Job::new()?;
        self.config.secret = random_id()?;
        let pipe_name = format!(
            r"\\.\pipe\kadasta-{}-{}",
            self.config.session_id,
            random_id()?
        );
        let pipe = Pipe::create(&pipe_name)?;
        self.config.pipe = pipe_name;
        write_json(
            Path::new(&self.profile)
                .join("kadasta-profile.json")
                .as_path(),
            &self.config,
        )?;
        let args = host_args(
            installation,
            &self.config.profile,
            url,
            self.headless,
            self.role,
        );
        let engine = engine_executable(installation)?;
        self.launcher_pid = match self.job.launch(&engine, &args, self.headless) {
            Ok(pid) => Some(pid),
            Err(error) => {
                let _ = self.job.stop();
                self.state = "start_failed".into();
                return Err(error);
            }
        };
        // The pipe already exists, so a fast client can connect before accept.
        // Do not leave an accept thread behind when engine validation/launch fails.
        serve(pipe, self.role, self.generation, events.clone());
        self.host_pid = None;
        self.link_pid = None;
        self.host_boot_id = None;
        self.last_seen = Instant::now();
        self.state = "starting".into();
        Ok(())
    }
    fn connected(
        &mut self,
        client_pid: u32,
        registration: Registration,
        output: SyncSender<ManagerMessage>,
        installation: &Path,
    ) -> io::Result<()> {
        if self.output.is_some()
            || self.state != "starting"
            || registration.session_id != self.config.session_id
            || registration.secret != self.config.secret
        {
            return Err(invalid("Private assignment rejected"));
        }
        let HostMessage::Hello {
            protocol,
            role,
            host_boot_id,
            host_pid,
            headless,
        } = registration.hello
        else {
            return Err(invalid("Missing host hello"));
        };
        if protocol != PROTOCOL
            || role != self.role
            || !valid_id(&host_boot_id)
            || headless != self.headless
        {
            return Err(invalid("Host role/boot/mode mismatch"));
        }
        self.job.contains(
            client_pid,
            &installation.join("kadasta/kadasta-runtime.exe"),
        )?;
        self.job
            .contains(host_pid, &engine_executable(installation)?)?;
        self.host_pid = Some(host_pid);
        self.link_pid = Some(client_pid);
        self.host_boot_id = Some(host_boot_id);
        self.output = Some(output);
        self.last_seen = Instant::now();
        self.state = "connected".into();
        self.send(ManagerMessage::Ready {
            protocol: PROTOCOL.into(),
            role,
            session_id: self.config.session_id.clone(),
        })
    }
    fn send(&self, message: ManagerMessage) -> io::Result<()> {
        if let Some(output) = &self.output {
            output
                .try_send(message)
                .map_err(|_| invalid("Host output queue unavailable"))?;
        }
        Ok(())
    }
    fn send_task_status(&mut self, task: &TaskStatus) -> io::Result<()> {
        if self.output.is_some() && self.last_task_status.as_ref() != Some(task) {
            self.send(ManagerMessage::TaskStatus { task: task.clone() })?;
            self.last_task_status = Some(task.clone());
        }
        Ok(())
    }
    fn stop(&mut self, state: &str) -> io::Result<()> {
        self.output = None;
        self.pending_stop = Some(state.into());
        self.state = if self.role == Role::Worker && state != "stopped" {
            "stopping".into()
        } else {
            state.into()
        };
        self.job.stop()
    }
}

fn accepts_event(host: &HostState, generation: u64) -> bool {
    host.generation == generation
}

enum AgentPendingKind {
    Start,
    Stop,
    Forwarded { mutation: bool },
}
struct AgentPending {
    id: String,
    generation: u64,
    deadline: Instant,
    kind: AgentPendingKind,
    reply: SyncSender<AgentReply>,
}
struct AgentDispatch {
    calls: mpsc::Receiver<crate::agent_control::AgentCall>,
    pending: Option<AgentPending>,
    endpoint_path: PathBuf,
    available: bool,
}
fn agent_reply(id: String, result: serde_json::Value, error: Option<&str>) -> AgentReply {
    AgentReply {
        protocol: AGENT_PROTOCOL.into(),
        request_id: id,
        ok: error.is_none(),
        result,
        error: error.map(str::to_owned),
    }
}
impl AgentDispatch {
    fn create(root: &Path, session_id: &str) -> io::Result<Self> {
        let endpoint = AgentEndpoint {
            protocol: AGENT_CONTROL_PROTOCOL.into(),
            session_id: session_id.into(),
            pipe: format!(r"\\.\pipe\kadasta-agent-{}", random_id()?),
            secret: random_id()?,
            runtime_pid: std::process::id(),
        };
        let calls = crate::agent_control::listen(&endpoint)?;
        let endpoint_path = root.join("kadasta-agent-control.json");
        write_json(&endpoint_path, &endpoint)?;
        Ok(Self {
            calls,
            pending: None,
            endpoint_path,
            available: true,
        })
    }
    fn ready(&self, worker: &HostState) -> bool {
        self.available && worker.headless && worker.state == "ready" && worker.output.is_some()
    }
    fn finish(&mut self, result: serde_json::Value, error: Option<&str>) {
        if let Some(pending) = self.pending.take() {
            let _ = pending
                .reply
                .try_send(agent_reply(pending.id, result, error));
        }
    }
    fn fail_pending(&mut self, error: &str) {
        let uncertain = self.pending.as_ref().is_some_and(|pending| {
            matches!(pending.kind, AgentPendingKind::Forwarded { mutation: true })
        });
        self.finish(
            serde_json::Value::Null,
            Some(if uncertain {
                "action_outcome_unknown"
            } else {
                error
            }),
        );
    }
    fn poll(
        &mut self,
        worker: &mut HostState,
        installation: &Path,
        options: &Options,
        events: &SyncSender<Event>,
    ) -> io::Result<()> {
        let call = match self.calls.try_recv() {
            Ok(call) => call,
            Err(mpsc::TryRecvError::Empty) => return Ok(()),
            Err(mpsc::TryRecvError::Disconnected) => {
                self.available = false;
                self.fail_pending("agent_unavailable");
                return Ok(());
            }
        };
        let id = call.request.request_id;
        if self.pending.is_some() {
            let _ =
                call.reply
                    .try_send(agent_reply(id, serde_json::Value::Null, Some("agent_busy")));
            return Ok(());
        }
        if !worker.headless || call.request.command.validate().is_err() {
            let _ = call.reply.try_send(agent_reply(
                id,
                serde_json::Value::Null,
                Some("invalid_agent_scope"),
            ));
            return Ok(());
        }
        let deadline = Instant::now() + Duration::from_secs(18);
        let kind = match call.request.command {
            AgentCommand::Start => {
                if self.ready(worker) {
                    let _ = call.reply.try_send(agent_reply(
                        id,
                        serde_json::json!({"state":"ready","workerPid":worker.host_pid}),
                        None,
                    ));
                    return Ok(());
                }
                if worker.job.active()? == 0 && worker.in_startable_state() {
                    if worker
                        .start(installation, &options.worker_url, events)
                        .is_err()
                    {
                        worker.state = "start_failed".into();
                        let _ = call.reply.try_send(agent_reply(
                            id,
                            serde_json::Value::Null,
                            Some("worker_start_failed"),
                        ));
                        return Ok(());
                    }
                } else if !matches!(worker.state.as_str(), "starting" | "connected") {
                    let _ = call.reply.try_send(agent_reply(
                        id,
                        serde_json::Value::Null,
                        Some("worker_not_ready"),
                    ));
                    return Ok(());
                }
                AgentPendingKind::Start
            }
            AgentCommand::Stop => {
                worker.stop("stopped_by_user")?;
                AgentPendingKind::Stop
            }
            command => {
                if !self.ready(worker) {
                    let _ = call.reply.try_send(agent_reply(
                        id,
                        serde_json::Value::Null,
                        Some("worker_not_ready"),
                    ));
                    return Ok(());
                }
                let mutation = matches!(
                    command,
                    AgentCommand::Navigate { .. }
                        | AgentCommand::Click { .. }
                        | AgentCommand::Fill { .. }
                        | AgentCommand::Select { .. }
                        | AgentCommand::Check { .. }
                );
                let deadline_unix_ms = std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .unwrap_or_default()
                    .as_millis() as u64
                    + 18_000;
                if worker
                    .send(ManagerMessage::AgentRequest {
                        request_id: id.clone(),
                        deadline_unix_ms,
                        command,
                    })
                    .is_err()
                {
                    let _ = call.reply.try_send(agent_reply(
                        id,
                        serde_json::Value::Null,
                        Some("agent_queue_full"),
                    ));
                    return Ok(());
                }
                AgentPendingKind::Forwarded { mutation }
            }
        };
        self.pending = Some(AgentPending {
            id,
            generation: worker.generation,
            deadline,
            kind,
            reply: call.reply,
        });
        Ok(())
    }
    fn result(
        &mut self,
        generation: u64,
        id: String,
        ok: bool,
        result: serde_json::Value,
        error: Option<String>,
    ) -> bool {
        if !self.pending.as_ref().is_some_and(|p| {
            p.id == id
                && p.generation == generation
                && matches!(p.kind, AgentPendingKind::Forwarded { .. })
        }) || ok == error.is_some()
            || error.as_ref().is_some_and(|code| {
                code.is_empty()
                    || code.len() > 64
                    || !code.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
            })
            || serde_json::to_vec(&result).map_or(true, |bytes| bytes.len() > 48_000)
        {
            return false;
        }
        if error.as_deref() == Some("deadline_exceeded") {
            self.fail_pending("agent_timeout");
        } else {
            self.finish(result, error.as_deref());
        }
        true
    }
    fn tick(&mut self, worker: &mut HostState) -> io::Result<()> {
        let Some(pending) = self.pending.as_ref() else {
            return Ok(());
        };
        if pending.generation != worker.generation {
            self.fail_pending("worker_restarted");
        } else if Instant::now() >= pending.deadline {
            worker.stop("stopped_by_user")?;
            self.fail_pending("agent_timeout");
        } else {
            match pending.kind {
                AgentPendingKind::Start if self.ready(worker) => self.finish(
                    serde_json::json!({"state":"ready","workerPid":worker.host_pid}),
                    None,
                ),
                AgentPendingKind::Stop if worker.job.active()? == 0 => self.finish(
                    serde_json::json!({"state":"stopped","workerPid":null}),
                    None,
                ),
                AgentPendingKind::Start
                    if !matches!(worker.state.as_str(), "starting" | "connected" | "ready") =>
                {
                    self.fail_pending("worker_start_failed")
                }
                AgentPendingKind::Forwarded { .. } if !self.ready(worker) => {
                    self.fail_pending("worker_unavailable")
                }
                _ => {}
            }
        }
        Ok(())
    }
}
impl Drop for AgentDispatch {
    fn drop(&mut self) {
        self.fail_pending("runtime_stopped");
        let _ = fs::remove_file(&self.endpoint_path);
    }
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Report<'a> {
    stage: u32,
    session_id: &'a str,
    runtime_pid: u32,
    state: &'a str,
    mode: &'a str,
    agent_dispatch_enabled: bool,
    user: &'a Option<HostState>,
    worker: &'a HostState,
    user_job_processes: u32,
    worker_job_processes: u32,
}

struct Options {
    installation: PathBuf,
    session: PathBuf,
    login: bool,
    user_url: String,
    worker_url: String,
    worker_url_explicit: bool,
    defer_worker: bool,
    eager_worker: bool,
    seconds: u64,
    monitor_smoke: bool,
    monitor_cycle_smoke: bool,
    shared_profile: bool,
}
fn options(args: &[String]) -> io::Result<Options> {
    let mut result = Options {
        installation: PathBuf::new(),
        session: PathBuf::new(),
        login: false,
        user_url: "about:blank".into(),
        worker_url: "about:blank".into(),
        worker_url_explicit: false,
        defer_worker: false,
        eager_worker: false,
        seconds: 0,
        monitor_smoke: false,
        monitor_cycle_smoke: false,
        shared_profile: true,
    };
    let mut index = 0;
    while index < args.len() {
        let key = args[index].as_str();
        index += 1;
        if key == "--login-worker" {
            result.login = true;
            result.shared_profile = false;
            continue;
        }
        if key == "--isolated-worker" {
            result.shared_profile = false;
            continue;
        }
        if key == "--monitor-smoke" {
            result.monitor_smoke = true;
            continue;
        }
        if key == "--monitor-cycle-smoke" {
            result.monitor_cycle_smoke = true;
            continue;
        }
        if key == "--defer-worker" {
            result.defer_worker = true;
            continue;
        }
        if key == "--eager-worker" {
            result.eager_worker = true;
            continue;
        }
        let value = args
            .get(index)
            .ok_or_else(|| invalid("Missing argument value"))?;
        index += 1;
        match key {
            "--installation" => result.installation = PathBuf::from(value),
            "--session" => result.session = PathBuf::from(value),
            "--user-url" => result.user_url = value.clone(),
            "--worker-url" => {
                result.worker_url = value.clone();
                result.worker_url_explicit = true;
            }
            "--run-seconds" => {
                result.seconds = value.parse().map_err(|_| invalid("Invalid duration"))?
            }
            _ => return Err(invalid("Unknown runtime argument")),
        }
    }
    if result.defer_worker && result.eager_worker {
        return Err(invalid(
            "--defer-worker and --eager-worker are mutually exclusive",
        ));
    }
    for url in [&result.user_url, &result.worker_url] {
        if url.len() > 4096
            || url.contains(['\0', '\r', '\n'])
            || !(url == "about:blank" || url.starts_with("http://") || url.starts_with("https://"))
        {
            return Err(invalid(
                "Only explicit HTTP(S) or blank startup pages are supported",
            ));
        }
    }
    if result.seconds > 3600 || !result.installation.is_absolute() || !result.session.is_absolute()
    {
        return Err(invalid(
            "Use absolute installation/session paths and a bounded duration",
        ));
    }
    Ok(result)
}

pub fn run() -> io::Result<()> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.first().map(String::as_str) == Some("--link") {
        if args.len() != 2 {
            return Err(invalid("Use --link PROFILE"));
        }
        return link(Path::new(&args[1]));
    }
    let options = options(&args)?;
    no_reparse(&options.installation)?;
    no_reparse(&options.session)?;
    let installation = canonical(&options.installation)?;
    if std::env::current_exe()?.canonicalize()?
        != installation
            .join("kadasta/kadasta-runtime.exe")
            .canonicalize()?
    {
        return Err(invalid(
            "Run the assembled runtime through the verified launcher",
        ));
    }
    if options.shared_profile && !options.login {
        return shared_runtime::run_shared(options);
    }
    let workspace = installation
        .parent()
        .and_then(Path::parent)
        .ok_or_else(|| invalid("Invalid installation"))?
        .join("work");
    if options
        .session
        .components()
        .any(|component| component == Component::ParentDir)
    {
        return Err(invalid("Session paths cannot contain parent traversal"));
    }
    fs::create_dir_all(&workspace)?;
    if !options.session.starts_with(canonical(&workspace)?) || options.session == workspace {
        return Err(invalid(
            "Runtime sessions must be under this repository's work directory",
        ));
    }
    fs::create_dir_all(&options.session)?;
    let root = canonical(&options.session)?;
    if !root.starts_with(canonical(&workspace)?) {
        return Err(invalid("Resolved session is outside the workspace"));
    }
    let session_marker = root.join("kadasta-session.json");
    if !session_marker.exists() && fs::read_dir(&root)?.next().is_some() {
        return Err(invalid("Refusing an unmarked session directory"));
    }
    if session_marker.exists() {
        let previous: SessionMarker = serde_json::from_slice(&fs::read(&session_marker)?)?;
        if previous.stage != 1
            || !matches!(
                previous.profile_policy.as_str(),
                "separate-persistent-explicit-login" | "shared-persistent-human-agent"
            )
        {
            return Err(invalid("Refusing a foreign session marker"));
        }
    }
    private_directory(&root)?;
    let _lease = exclusive_file(&root.join("runtime.lock"))?;
    write_json(
        &session_marker,
        &serde_json::json!({"stage":1,"profilePolicy":"separate-persistent-explicit-login"}),
    )?;
    let session_id = random_id()?;
    let (events, input) = mpsc::sync_channel(16);
    let mut agent = if options.login {
        let _ = fs::remove_file(root.join("kadasta-agent-control.json"));
        None
    } else {
        Some(AgentDispatch::create(&root, &session_id)?)
    };
    let mut worker = HostState::create(
        &root,
        Role::Worker,
        !options.login,
        &session_id,
        &options,
        &events,
        options.login
            || options.eager_worker
            || (options.worker_url_explicit && !options.defer_worker),
    )?;
    let mut user = if options.login {
        None
    } else {
        Some(HostState::create(
            &root,
            Role::User,
            false,
            &session_id,
            &options,
            &events,
            true,
        )?)
    };
    let start = Instant::now();
    let mut last_report = Instant::now() - Duration::from_secs(2);
    let mut report_file = ReportFile::new(root.join("runtime-status.json"));
    let mut stop = false;
    let mut failed = false;
    while !stop {
        if let Some(agent) = &mut agent {
            agent.poll(&mut worker, &installation, &options, &events)?;
        }
        match input.recv_timeout(Duration::from_millis(250)) {
            Ok(event) => {
                match event {
                    Event::Connected {
                        role,
                        generation,
                        client_pid,
                        registration,
                        output,
                    } => {
                        let host = if role == Role::Worker {
                            &mut worker
                        } else {
                            user.as_mut()
                                .ok_or_else(|| invalid("Unexpected user link"))?
                        };
                        if !accepts_event(host, generation) {
                            continue;
                        }
                        if host
                            .connected(client_pid, registration, output, &installation)
                            .is_err()
                        {
                            host.stop("registration_failed")?;
                            if role == Role::User || options.login {
                                stop = true;
                            }
                            failed = true;
                        }
                    }
                    Event::Message(role, generation, message) => {
                        let host = if role == Role::Worker {
                            &mut worker
                        } else {
                            user.as_mut()
                                .ok_or_else(|| invalid("Unexpected user message"))?
                        };
                        if !accepts_event(host, generation) || host.output.is_none() {
                            continue;
                        }
                        host.last_seen = Instant::now();
                        match message {
                            HostMessage::AgentResult {
                                request_id,
                                ok,
                                result,
                                error,
                            } if role == Role::Worker && host.headless => {
                                let expired = error.as_deref() == Some("deadline_exceeded");
                                if !agent.as_mut().is_some_and(|agent| {
                                    agent.result(generation, request_id, ok, result, error)
                                }) {
                                    host.stop("protocol_failed")?;
                                } else if expired {
                                    host.stop("stopped_by_user")?;
                                }
                            }
                            HostMessage::Status {
                                page_count,
                                monitor_present,
                            } if page_count <= 64 && (role == Role::User || !monitor_present) => {
                                host.page_count = page_count;
                                host.monitor_present = monitor_present;
                                host.state = "ready".into();
                            }
                            HostMessage::MonitorAction {
                                action: MonitorAction::StartWorker,
                            } if role == Role::User => {
                                let should_start =
                                    worker.in_startable_state() && worker.job.active()? == 0;
                                if should_start
                                    && worker
                                        .start(&installation, &options.worker_url, &events)
                                        .is_err()
                                {
                                    worker.state = "start_failed".into();
                                    worker.launcher_pid = None;
                                }
                            }
                            HostMessage::MonitorAction {
                                action: MonitorAction::StopWorker,
                            } if role == Role::User => {
                                if matches!(
                                    worker.state.as_str(),
                                    "starting" | "connected" | "ready"
                                ) {
                                    worker.stop("stopped_by_user")?;
                                }
                            }
                            HostMessage::Closing => {
                                host.state = "closing".into();
                                host.output = None;
                            }
                            _ => {
                                host.stop("protocol_failed")?;
                                if role == Role::User || options.login {
                                    stop = true;
                                }
                                failed = true;
                            }
                        }
                    }
                    Event::Disconnected(role, generation) => {
                        let host = if role == Role::Worker {
                            &mut worker
                        } else {
                            user.as_mut()
                                .ok_or_else(|| invalid("Unexpected disconnect"))?
                        };
                        if !accepts_event(host, generation) {
                            continue;
                        }
                        if matches!(host.state.as_str(), "ready" | "connected" | "starting") {
                            host.stop("disconnected")?;
                        }
                        if (role == Role::User || options.login) && host.state != "closing" {
                            stop = true;
                        }
                    }
                }
                last_report = Instant::now() - Duration::from_secs(2);
            }
            Err(mpsc::RecvTimeoutError::Timeout) => {}
            Err(_) => {
                stop = true;
                failed = true;
            }
        }
        if options.seconds != 0 && start.elapsed().as_secs() >= options.seconds {
            stop = true;
        }
        for host in user.iter_mut().chain(std::iter::once(&mut worker)) {
            if host.role == Role::Worker && host.state == "stopping" && host.job.active()? == 0 {
                host.state = host.pending_stop.take().unwrap_or_else(|| "standby".into());
                host.launcher_pid = None;
                host.host_pid = None;
                host.link_pid = None;
                host.host_boot_id = None;
                host.output = None;
                host.page_count = 0;
                host.monitor_present = false;
            }
            if host.state == "closing"
                && (host.job.active()? == 0 || host.last_seen.elapsed() > Duration::from_secs(30))
            {
                host.stop("closed")?;
                if host.role == Role::User || options.login {
                    stop = true;
                }
            }
            if matches!(host.state.as_str(), "starting" | "connected" | "ready")
                && (host.job.active()? == 0 || host.last_seen.elapsed() > Duration::from_secs(30))
            {
                host.stop("unavailable")?;
                if host.role == Role::User || options.login {
                    stop = true;
                }
                failed = true;
            }
        }
        if last_report.elapsed() >= Duration::from_secs(1) {
            let task = TaskStatus {
                state: worker.state.clone(),
                worker_pid: worker.host_pid,
                headless: worker.headless,
                profile_label: "Dedicated persistent worker profile".into(),
                page_count: worker.page_count,
                agent_dispatch_enabled: agent.as_ref().is_some_and(|agent| agent.ready(&worker)),
                shared_profile: false,
            };
            for host in user.iter_mut().chain(std::iter::once(&mut worker)) {
                if host.send_task_status(&task).is_err() {
                    stop = true;
                    failed = true;
                }
            }
            save_report(
                &mut report_file,
                &session_id,
                "running",
                options.login,
                &user,
                &worker,
                agent.as_ref().is_some_and(|agent| agent.ready(&worker)),
            )?;
            last_report = Instant::now();
        }
        if let Some(agent) = &mut agent {
            agent.tick(&mut worker)?;
        }
    }
    worker.stop("stopped")?;
    if let Some(host) = &mut user {
        host.stop("stopped")?;
    }
    let deadline = Instant::now() + Duration::from_secs(5);
    while (worker.job.active()? != 0
        || user
            .as_ref()
            .map(|h| h.job.active())
            .transpose()?
            .unwrap_or(0)
            != 0)
        && Instant::now() < deadline
    {
        thread::sleep(Duration::from_millis(25));
    }
    save_report(
        &mut report_file,
        &session_id,
        "stopped",
        options.login,
        &user,
        &worker,
        false,
    )?;
    if worker.job.active()? != 0
        || user
            .as_ref()
            .map(|h| h.job.active())
            .transpose()?
            .unwrap_or(0)
            != 0
    {
        return Err(invalid(
            "Owned process cleanup did not complete within the deadline",
        ));
    }
    if failed {
        Err(invalid(
            "Runtime boundary/startup failure; inspect the redacted session report",
        ))
    } else {
        Ok(())
    }
}

fn save_report(
    file: &mut ReportFile,
    session_id: &str,
    state: &str,
    login: bool,
    user: &Option<HostState>,
    worker: &HostState,
    agent_dispatch_enabled: bool,
) -> io::Result<()> {
    file.write(&Report {
        stage: 1,
        session_id,
        runtime_pid: std::process::id(),
        state,
        mode: if login {
            "worker-login"
        } else {
            "user-and-headless-worker"
        },
        agent_dispatch_enabled,
        user,
        worker,
        user_job_processes: user
            .as_ref()
            .map(|h| h.job.active())
            .transpose()?
            .unwrap_or(0),
        worker_job_processes: worker.job.active()?,
    })
    .map(|_| ())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn interrupted_mutations_report_uncertain_without_replay() {
        for mutation in [false, true] {
            let (_calls, input) = mpsc::sync_channel(1);
            let (output, reply) = mpsc::sync_channel(1);
            let mut agent = AgentDispatch {
                calls: input,
                available: true,
                endpoint_path: std::env::temp_dir()
                    .join(format!("kadasta-uncreated-{}", random_id().unwrap())),
                pending: Some(AgentPending {
                    id: "request-1".into(),
                    generation: 3,
                    deadline: Instant::now() + Duration::from_secs(1),
                    kind: AgentPendingKind::Forwarded { mutation },
                    reply: output,
                }),
            };
            assert!(!agent.result(2, "request-1".into(), true, serde_json::Value::Null, None));
            assert!(
                agent.pending.is_some(),
                "late generations must not resolve current work"
            );
            agent.fail_pending("worker_unavailable");
            let result = reply.try_recv().unwrap();
            assert!(!result.ok);
            assert_eq!(
                result.error.as_deref(),
                Some(if mutation {
                    "action_outcome_unknown"
                } else {
                    "worker_unavailable"
                })
            );
            assert!(agent.pending.is_none());
            assert!(
                reply.try_recv().is_err(),
                "an interrupted action must have one reply"
            );
        }
    }

    #[test]
    fn report_writes_only_changed_state_and_preserves_final_update() {
        let path =
            std::env::temp_dir().join(format!("kadasta-report-{}.json", random_id().unwrap()));
        let mut file = ReportFile::new(path.clone());
        let ready = serde_json::json!({"state":"ready","pageCount":1});
        assert!(file.write(&ready).unwrap());
        assert!(!file.write(&ready).unwrap());
        let stopped = serde_json::json!({"state":"stopped","pageCount":0});
        assert!(file.write(&stopped).unwrap());
        assert_eq!(
            serde_json::from_slice::<serde_json::Value>(&fs::read(&path).unwrap()).unwrap(),
            stopped
        );
        fs::remove_file(path).unwrap();
    }

    #[test]
    fn app_argument_precedes_headless_and_profile_arguments() {
        let args = host_args(
            Path::new(r"C:\Kadasta"),
            r"C:\work\profile",
            "about:blank",
            true,
            Role::Worker,
        );
        assert_eq!(args[0], "-app");
        assert_eq!(
            args[1],
            Path::new(r"C:\Kadasta")
                .join("browser/application.ini")
                .to_string_lossy()
        );
        assert_eq!(args[2], "-headless");
        assert_eq!(
            args[3..],
            [
                "-no-remote",
                "-profile",
                r"C:\work\profile",
                "-new-window",
                "about:blank"
            ]
        );
    }

    #[test]
    fn clean_user_launch_resumes_native_session_without_forced_blank_tab() {
        let args = host_args(
            Path::new(r"C:\Kadasta"),
            r"C:\work\profile",
            "about:blank",
            false,
            Role::User,
        );
        assert!(!args.contains(&"-new-window".into()));
        assert_eq!(args.last().map(String::as_str), Some("-browser"));
    }

    #[test]
    fn explicit_user_url_and_worker_blank_launch_remain_eager() {
        let user = host_args(
            Path::new(r"C:\Kadasta"),
            r"C:\work\profile",
            "https://example.test",
            false,
            Role::User,
        );
        assert_eq!(
            user.last().map(String::as_str),
            Some("https://example.test")
        );
        let worker = host_args(
            Path::new(r"C:\Kadasta"),
            r"C:\work\profile",
            "about:blank",
            false,
            Role::Worker,
        );
        assert_eq!(worker.last().map(String::as_str), Some("about:blank"));
    }

    #[test]
    fn startup_pref_migration_preserves_line_endings_and_unrelated_content() {
        let path = std::env::temp_dir().join(format!("kadasta-user-{}.js", random_id().unwrap()));
        let original = b"// keep\r\nuser_pref(\"browser.startup.page\", 0);\r\nuser_pref(\"browser.startup.page\", 10);\r\n";
        fs::write(&path, original).unwrap();
        migrate_human_startup_pref(&path).unwrap();
        assert_eq!(
            fs::read(&path).unwrap(),
            b"// keep\r\nuser_pref(\"browser.startup.page\", 3);\r\nuser_pref(\"browser.startup.page\", 10);\r\n"
        );
        fs::remove_file(path).unwrap();
    }

    #[test]
    fn generated_profile_prefs_keep_restore_enabled_only_for_humans() {
        let user = generated_user_prefs(Role::User);
        let worker = generated_user_prefs(Role::Worker);
        assert!(user.contains("user_pref(\"browser.startup.page\", 3);"));
        assert!(worker.contains("user_pref(\"browser.startup.page\", 0);"));
        assert!(!worker.contains("user_pref(\"browser.startup.page\", 3);"));
    }

    #[test]
    fn startup_arguments_do_not_open_privileged_content() {
        let base = [
            "--installation",
            "C:\\runtime",
            "--session",
            "C:\\work\\session",
            "--worker-url",
        ];
        for url in [
            "javascript:alert(1)",
            "file:///C:/secret",
            "chrome://browser/content/browser.xhtml",
        ] {
            let args = base
                .into_iter()
                .chain([url])
                .map(str::to_string)
                .collect::<Vec<_>>();
            assert!(options(&args).is_err());
        }
    }

    #[test]
    fn worker_launch_policy_defaults_to_standby_and_preserves_explicit_eager_mode() {
        let base = vec![
            "--installation".into(),
            "C:\\runtime".into(),
            "--session".into(),
            "C:\\work\\session".into(),
        ];
        let defaults = options(&base).unwrap();
        assert!(!defaults.worker_url_explicit);
        assert!(!defaults.defer_worker);
        assert!(!defaults.eager_worker);
        assert!(!defaults.login);
        let mut explicit = base.clone();
        explicit.extend(["--worker-url".into(), "https://worker.test".into()]);
        assert!(options(&explicit).unwrap().worker_url_explicit);
        let mut deferred = explicit;
        deferred.push("--defer-worker".into());
        assert!(options(&deferred).unwrap().defer_worker);
        let mut conflicting = base;
        conflicting.extend(["--defer-worker".into(), "--eager-worker".into()]);
        assert!(options(&conflicting).is_err());
    }

    #[test]
    fn stale_generation_events_are_rejected() {
        let host = HostState {
            role: Role::Worker,
            profile: r"C:\work\session\worker-profile".into(),
            headless: true,
            state: "starting".into(),
            launcher_pid: None,
            generation: 7,
            host_pid: None,
            link_pid: None,
            host_boot_id: None,
            page_count: 0,
            monitor_present: false,
            job: Job::new().unwrap(),
            config: LinkConfig {
                stage: 1,
                role: Role::Worker,
                session_id: "s".into(),
                pipe: "p".into(),
                secret: "x".into(),
                profile: r"C:\work\session\worker-profile".into(),
                headless: true,
                monitor_smoke: false,
                monitor_cycle_smoke: false,
                shared_profile: false,
            },
            output: None,
            last_task_status: None,
            pending_stop: None,
            last_seen: Instant::now(),
        };
        assert!(accepts_event(&host, 7));
        assert!(!accepts_event(&host, 6));
    }
}
