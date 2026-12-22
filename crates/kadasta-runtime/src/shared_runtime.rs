use super::*;

struct Pending {
    id: String,
    generation: u64,
    deadline: Instant,
    mutation: bool,
    kind: PendingKind,
    reply: SyncSender<AgentReply>,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum PendingKind {
    Start,
    Stop,
    Command,
}

struct SharedDispatch {
    calls: mpsc::Receiver<crate::agent_control::AgentCall>,
    pending: Option<Pending>,
    generation: u64,
    workspace_ready: bool,
    workspace_state: String,
    workspace_page_count: u32,
    endpoint_path: PathBuf,
}

impl SharedDispatch {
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
            generation: 0,
            workspace_ready: false,
            workspace_state: "standby".into(),
            workspace_page_count: 0,
            endpoint_path,
        })
    }
    fn reply(&mut self, result: serde_json::Value, error: Option<&str>) {
        if let Some(p) = self.pending.take() {
            let _ = p.reply.try_send(agent_reply(p.id, result, error));
        }
    }
    fn fail(&mut self, error: &str) {
        let uncertain = self.pending.as_ref().is_some_and(|p| p.mutation);
        self.reply(
            serde_json::Value::Null,
            Some(if uncertain {
                "action_outcome_unknown"
            } else {
                error
            }),
        );
    }
    fn poll(&mut self, user: &HostState) -> io::Result<()> {
        let call = match self.calls.try_recv() {
            Ok(call) => call,
            Err(mpsc::TryRecvError::Empty) => return Ok(()),
            Err(mpsc::TryRecvError::Disconnected) => {
                self.fail("agent_unavailable");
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
        if call.request.command.validate().is_err()
            || user.output.is_none()
            || user.state != "ready"
        {
            let _ = call.reply.try_send(agent_reply(
                id,
                serde_json::Value::Null,
                Some("worker_not_ready"),
            ));
            return Ok(());
        }
        let command = call.request.command;
        if matches!(&command, AgentCommand::Start) && start_is_gated(&self.workspace_state) {
            let _ = call.reply.try_send(agent_reply(
                id,
                serde_json::Value::Null,
                Some("worker_stopping"),
            ));
            return Ok(());
        }
        let deadline = Instant::now() + Duration::from_secs(18);
        match command {
            AgentCommand::Start => {
                if self.workspace_ready {
                    let _ = call.reply.try_send(agent_reply(
                        id,
                        serde_json::json!({"state":"ready","generation":self.generation}),
                        None,
                    ));
                    return Ok(());
                }
                self.generation = next_generation(self.generation);
                let generation = self.generation;
                self.workspace_state = "starting".into();
                user.send(ManagerMessage::SharedWorkerAction {
                    action: SharedWorkerAction::StartWorker,
                    generation,
                })?;
                self.pending = Some(Pending {
                    id,
                    generation,
                    deadline,
                    mutation: false,
                    kind: PendingKind::Start,
                    reply: call.reply,
                });
            }
            AgentCommand::Stop => {
                self.generation = next_generation(self.generation);
                let generation = self.generation;
                self.workspace_state = "stopping".into();
                self.workspace_ready = false;
                user.send(ManagerMessage::SharedWorkerAction {
                    action: SharedWorkerAction::StopWorker,
                    generation,
                })?;
                self.pending = Some(Pending {
                    id,
                    generation,
                    deadline,
                    mutation: false,
                    kind: PendingKind::Stop,
                    reply: call.reply,
                });
            }
            command => {
                if !self.workspace_ready {
                    let _ = call.reply.try_send(agent_reply(
                        id,
                        serde_json::Value::Null,
                        Some("worker_not_ready"),
                    ));
                    return Ok(());
                }
                let generation = self.generation;
                let mutation = matches!(
                    command,
                    AgentCommand::Navigate { .. }
                        | AgentCommand::Click { .. }
                        | AgentCommand::Fill { .. }
                        | AgentCommand::Select { .. }
                        | AgentCommand::Check { .. }
                );
                user.send(ManagerMessage::AgentRequest {
                    request_id: id.clone(),
                    deadline_unix_ms: unix_ms() + 18_000,
                    command,
                })?;
                self.pending = Some(Pending {
                    id,
                    generation,
                    deadline,
                    mutation,
                    kind: PendingKind::Command,
                    reply: call.reply,
                });
            }
        }
        Ok(())
    }
    fn status(
        &mut self,
        user: &HostState,
        state: String,
        generation: u64,
        page_count: u32,
    ) -> io::Result<()> {
        if generation != self.generation
            || page_count > 64
            || !matches!(
                state.as_str(),
                "starting" | "ready" | "stopping" | "stopped_by_user" | "standby" | "start_failed"
            )
        {
            return Ok(());
        }
        self.workspace_state = state.clone();
        self.workspace_page_count = page_count;
        self.workspace_ready = state == "ready";
        if let Some(p) = self.pending.as_ref() {
            if p.generation != generation {
                return Ok(());
            }
            if p.kind == PendingKind::Command && state != "ready" {
                self.fail(if p.mutation {
                    "action_outcome_unknown"
                } else {
                    "worker_unavailable"
                });
                return Ok(());
            }
            if p.kind == PendingKind::Command {
                return Ok(());
            }
            if state == "ready" && p.kind == PendingKind::Start {
                self.reply(
                    serde_json::json!({"state":"ready","pageCount":page_count}),
                    None,
                );
            } else if (state == "stopped_by_user" || state == "standby")
                && p.kind == PendingKind::Stop
            {
                self.reply(serde_json::json!({"state":state}), None);
            } else if state == "start_failed" && p.kind == PendingKind::Start {
                self.reply(serde_json::Value::Null, Some("worker_start_failed"));
            }
        }
        let _ = user;
        Ok(())
    }
    fn result(&mut self, id: String, ok: bool, result: serde_json::Value, error: Option<String>) {
        let valid_error = error.as_ref().is_none_or(|code| {
            !code.is_empty()
                && code.len() <= 64
                && code.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
        });
        let bounded = serde_json::to_vec(&result).is_ok_and(|bytes| bytes.len() <= 48_000);
        if valid_error
            && bounded
            && self
                .pending
                .as_ref()
                .is_some_and(|p| p.id == id && p.generation == self.generation)
            && ok != error.is_some()
        {
            if error.as_deref() == Some("deadline_exceeded") {
                self.fail("agent_timeout");
            } else {
                self.reply(result, error.as_deref());
            }
        }
    }
    fn tick(&mut self, user: &HostState) -> io::Result<()> {
        if let Some(p) = self.pending.as_ref() {
            if Instant::now() >= p.deadline {
                self.generation = next_generation(self.generation);
                self.workspace_ready = false;
                self.workspace_state = "stopping".into();
                let generation = self.generation;
                user.send(ManagerMessage::SharedWorkerAction {
                    action: SharedWorkerAction::StopWorker,
                    generation,
                })?;
                self.fail("agent_timeout");
            }
        }
        Ok(())
    }
    fn monitor_action(&mut self, user: &HostState, action: MonitorAction) -> io::Result<()> {
        match action {
            MonitorAction::StartWorker => {
                if start_is_gated(&self.workspace_state) || self.workspace_ready {
                    return Ok(());
                }
                self.generation = next_generation(self.generation);
                self.workspace_state = "starting".into();
                user.send(ManagerMessage::SharedWorkerAction {
                    action: SharedWorkerAction::StartWorker,
                    generation: self.generation,
                })?;
            }
            MonitorAction::StopWorker => {
                if self.pending.is_some() {
                    self.fail("worker_stopped");
                }
                self.generation = next_generation(self.generation);
                self.workspace_ready = false;
                self.workspace_state = "stopping".into();
                user.send(ManagerMessage::SharedWorkerAction {
                    action: SharedWorkerAction::StopWorker,
                    generation: self.generation,
                })?;
            }
        }
        Ok(())
    }
}

fn next_generation(current: u64) -> u64 {
    current.wrapping_add(1).max(1)
}
fn start_is_gated(state: &str) -> bool {
    state == "stopping"
}

fn unix_ms() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64
}

impl Drop for SharedDispatch {
    fn drop(&mut self) {
        self.fail("runtime_stopped");
        let _ = fs::remove_file(&self.endpoint_path);
    }
}

pub fn run_shared(options: Options) -> io::Result<()> {
    no_reparse(&options.installation)?;
    no_reparse(&options.session)?;
    let installation = canonical(&options.installation)?;
    let workspace = installation
        .parent()
        .and_then(Path::parent)
        .ok_or_else(|| invalid("Invalid installation"))?
        .join("work");
    if options
        .session
        .components()
        .any(|c| c == Component::ParentDir)
    {
        return Err(invalid("Session paths cannot contain parent traversal"));
    }
    fs::create_dir_all(&workspace)?;
    fs::create_dir_all(&options.session)?;
    if !options.session.starts_with(canonical(&workspace)?) || options.session == workspace {
        return Err(invalid(
            "Runtime sessions must be under this repository's work directory",
        ));
    }
    let root = canonical(&options.session)?;
    private_directory(&root)?;
    let marker = root.join("kadasta-session.json");
    if !marker.exists() && fs::read_dir(&root)?.next().is_some() {
        return Err(invalid("Refusing an unmarked session directory"));
    }
    if marker.exists() {
        let old: serde_json::Value = serde_json::from_slice(&fs::read(&marker)?)?;
        if old.get("stage") != Some(&serde_json::json!(1))
            || !matches!(
                old.get("profilePolicy").and_then(|v| v.as_str()),
                Some("shared-persistent-human-agent") | Some("separate-persistent-explicit-login")
            )
        {
            return Err(invalid("Refusing a foreign session marker"));
        }
    }
    let _lease = exclusive_file(&root.join("runtime.lock"))?;
    write_json(
        &marker,
        &serde_json::json!({"stage":1,"profilePolicy":"shared-persistent-human-agent"}),
    )?;
    let session_id = random_id()?;
    let (events, input) = mpsc::sync_channel(16);
    let mut agent = SharedDispatch::create(&root, &session_id)?;
    let mut user = HostState::create(
        &root,
        Role::User,
        false,
        &session_id,
        &options,
        &events,
        true,
    )?;
    let start = Instant::now();
    let mut report_file = ReportFile::new(root.join("runtime-status.json"));
    let mut last_report = Instant::now() - Duration::from_secs(2);
    let mut stop = false;
    let mut failed = false;
    let mut shutdown_deadline = None;
    while !stop {
        if shutdown_deadline.is_none() {
            agent.poll(&user)?;
        }
        match input.recv_timeout(Duration::from_millis(250)) {
            Ok(Event::Connected {
                role: Role::User,
                generation,
                client_pid,
                registration,
                output,
            }) if accepts_event(&user, generation) => {
                if user
                    .connected(client_pid, registration, output, &installation)
                    .is_err()
                {
                    user.stop("registration_failed")?;
                    failed = true;
                    stop = true;
                }
            }
            Ok(Event::Message(Role::User, generation, message))
                if accepts_event(&user, generation) && user.output.is_some() =>
            {
                user.last_seen = Instant::now();
                match message {
                    HostMessage::Status {
                        page_count,
                        monitor_present,
                    } if page_count <= 64 => {
                        user.page_count = page_count;
                        user.monitor_present = monitor_present;
                        user.state = "ready".into();
                    }
                    HostMessage::SharedWorkerStatus {
                        state,
                        generation,
                        page_count,
                    } => {
                        agent.status(&user, state, generation, page_count)?;
                    }
                    HostMessage::AgentResult {
                        request_id,
                        ok,
                        result,
                        error,
                    } => agent.result(request_id, ok, result, error),
                    HostMessage::MonitorAction { action } => agent.monitor_action(&user, action)?,
                    HostMessage::Closing => {
                        user.state = "closing".into();
                        user.output = None;
                        shutdown_deadline = Some(Instant::now() + Duration::from_secs(30));
                    }
                    _ => {
                        user.stop("protocol_failed")?;
                        failed = true;
                        stop = true;
                    }
                }
            }
            Ok(Event::Disconnected(Role::User, generation)) if accepts_event(&user, generation) => {
                if shutdown_deadline.is_none() {
                    failed = true;
                    user.state = "closing".into();
                    user.output = None;
                    shutdown_deadline = Some(Instant::now() + Duration::from_secs(30));
                }
            }
            Ok(_) => {}
            Err(mpsc::RecvTimeoutError::Disconnected) => {
                stop = true;
                failed = true;
            }
            Err(mpsc::RecvTimeoutError::Timeout) => {}
        }
        if shutdown_deadline.is_none() {
            agent.tick(&user)?;
        }
        let shutdown_expired = shutdown_deadline.is_some_and(|deadline| Instant::now() >= deadline);
        if shutdown_expired || (shutdown_deadline.is_some() && user.job.active()? == 0) {
            if user.job.active()? != 0 {
                user.stop("closed")?;
            }
            stop = true;
        }
        if options.seconds != 0 && start.elapsed().as_secs() >= options.seconds {
            if user.job.active()? != 0 {
                user.stop("closed")?;
            }
            user.state = "closing".into();
            stop = true;
        }
        if shutdown_deadline.is_none()
            && matches!(user.state.as_str(), "starting" | "connected" | "ready")
            && (user.job.active()? == 0 || user.last_seen.elapsed() > Duration::from_secs(30))
        {
            user.stop("unavailable")?;
            failed = true;
            shutdown_deadline = Some(Instant::now() + Duration::from_secs(30));
        }
        if last_report.elapsed() >= Duration::from_secs(1) {
            if user.output.is_some() {
                user.send_task_status(&TaskStatus {
                    state: agent.workspace_state.clone(),
                    worker_pid: user.host_pid,
                    headless: false,
                    profile_label: "Shared browser profile".into(),
                    page_count: agent.workspace_page_count,
                    agent_dispatch_enabled: agent.workspace_ready,
                    shared_profile: true,
                })?;
            }
            let user_value = serde_json::to_value(&user).map_err(io::Error::other)?;
            let report = serde_json::json!({"stage":1,"sessionId":session_id,"runtimePid":std::process::id(),"state":if failed{"failed"}else{"running"},"mode":"shared-human-agent","agentDispatchEnabled":agent.workspace_ready,"sharedProfile":true,"user":user_value,"worker":{"role":"worker","profile":user.profile,"headless":false,"state":agent.workspace_state,"hostPid":user.host_pid,"generation":agent.generation,"pageCount":agent.workspace_page_count},"userJobProcesses":user.job.active()?,"workerJobProcesses":0});
            report_file.write(&report)?;
            last_report = Instant::now();
        }
    }
    if user.job.active()? != 0 {
        let _ = user.stop("closed");
    }
    let user_value = serde_json::to_value(&user).map_err(io::Error::other)?;
    let final_report = serde_json::json!({"stage":1,"sessionId":session_id,"runtimePid":std::process::id(),"state":if failed{"failed"}else{"stopped"},"mode":"shared-human-agent","agentDispatchEnabled":false,"sharedProfile":true,"user":user_value,"worker":{"role":"worker","profile":user.profile,"headless":false,"state":agent.workspace_state,"hostPid":user.host_pid,"generation":agent.generation,"pageCount":agent.workspace_page_count},"userJobProcesses":user.job.active()? ,"workerJobProcesses":0});
    report_file.write(&final_report)?;
    if failed {
        Err(invalid("Shared runtime failed"))
    } else {
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::next_generation;
    #[test]
    fn workspace_generation_changes_only_for_lifecycle_and_never_zero() {
        assert_eq!(next_generation(0), 1);
        assert_eq!(next_generation(41), 42);
        assert_eq!(next_generation(u64::MAX), 1);
    }
    #[test]
    fn restart_is_gated_until_workspace_stop_ack() {
        assert!(super::start_is_gated("stopping"));
        assert!(!super::start_is_gated("standby"));
        assert!(!super::start_is_gated("ready"));
    }
}
