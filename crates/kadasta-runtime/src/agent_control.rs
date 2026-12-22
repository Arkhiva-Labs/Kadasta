use crate::{
    protocol::{
        AGENT_CONTROL_PROTOCOL, AGENT_PROTOCOL, AgentCommand, AgentEndpoint, AgentReply,
        AgentRequest,
    },
    windows::PipeStream,
};
use kadasta_protocol::{read_frame, write_frame};
use std::{
    io,
    sync::{
        atomic::{AtomicU64, Ordering},
        mpsc::{self, Receiver, SyncSender},
    },
    time::{SystemTime, UNIX_EPOCH},
};

const MAX_FRAME: usize = 65_536;
const CALL_TIMEOUT_MS: u32 = 22_000;
static REQUEST_COUNTER: AtomicU64 = AtomicU64::new(1);

fn request_id() -> String {
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    format!(
        "{:x}-{:x}",
        now,
        REQUEST_COUNTER.fetch_add(1, Ordering::Relaxed)
    )
}

pub fn request(endpoint: &AgentEndpoint, command: AgentCommand) -> io::Result<AgentReply> {
    command.validate()?;
    if endpoint.protocol != AGENT_CONTROL_PROTOCOL
        || endpoint.session_id.is_empty()
        || endpoint.secret.is_empty()
        || endpoint.runtime_pid == 0
        || !endpoint.pipe.starts_with(r"\\.\pipe\kadasta-agent-")
    {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "invalid_agent_endpoint",
        ));
    }
    let request_id = request_id();
    let request = AgentRequest {
        protocol: AGENT_CONTROL_PROTOCOL.into(),
        request_id: request_id.clone(),
        session_id: endpoint.session_id.clone(),
        secret: endpoint.secret.clone(),
        command,
    };
    let bytes = serde_json::to_vec(&request).map_err(io::Error::other)?;
    if bytes.len() > MAX_FRAME {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "agent_request_too_large",
        ));
    }
    let mut pipe = PipeStream::open(&endpoint.pipe)?.with_timeout(CALL_TIMEOUT_MS);
    write_frame(&mut pipe, &bytes)?;
    let reply = read_frame(&mut pipe)?
        .ok_or_else(|| io::Error::new(io::ErrorKind::UnexpectedEof, "agent_control_closed"))?;
    if reply.len() > MAX_FRAME {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "agent_reply_too_large",
        ));
    }
    let reply: AgentReply = serde_json::from_slice(&reply)
        .map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "invalid_agent_reply"))?;
    if reply.protocol != AGENT_PROTOCOL
        || reply.request_id != request_id
        || (reply.ok && reply.error.is_some())
        || (!reply.ok && reply.error.is_none())
    {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "agent_reply_mismatch",
        ));
    }
    Ok(reply)
}

pub struct AgentCall {
    pub request: AgentRequest,
    pub reply: SyncSender<AgentReply>,
}

fn failure(request_id: String, error: &str) -> AgentReply {
    AgentReply {
        protocol: AGENT_PROTOCOL.into(),
        request_id,
        ok: false,
        result: serde_json::Value::Null,
        error: Some(error.into()),
    }
}

/// Binds the control pipe before returning. The background listener accepts one
/// authenticated request at a time and hands it to the manager through a
/// bounded channel; it never executes browser actions itself.
pub fn listen(endpoint: &AgentEndpoint) -> io::Result<Receiver<AgentCall>> {
    if endpoint.protocol != AGENT_CONTROL_PROTOCOL
        || endpoint.session_id.is_empty()
        || endpoint.secret.is_empty()
        || endpoint.runtime_pid == 0
        || !endpoint.pipe.starts_with(r"\\.\pipe\kadasta-agent-")
    {
        return Err(io::Error::other("invalid_agent_endpoint"));
    }
    let first = crate::windows::Pipe::create(&endpoint.pipe)?;
    let (calls, receiver) = mpsc::sync_channel(1);
    let endpoint = endpoint.clone();
    std::thread::spawn(move || {
        let mut pipe = first;
        loop {
            let (mut stream, _pid) = match pipe.connect() {
                Ok(connection) => connection,
                Err(_) => {
                    std::thread::sleep(std::time::Duration::from_millis(25));
                    pipe = match crate::windows::Pipe::create(&endpoint.pipe) {
                        Ok(pipe) => pipe,
                        Err(_) => break,
                    };
                    continue;
                }
            };
            stream = stream.with_timeout(CALL_TIMEOUT_MS);
            let frame = match read_frame(&mut stream) {
                Ok(Some(bytes)) if bytes.len() <= MAX_FRAME => bytes,
                _ => {
                    drop(stream);
                    pipe = match crate::windows::Pipe::create(&endpoint.pipe) {
                        Ok(pipe) => pipe,
                        Err(_) => break,
                    };
                    continue;
                }
            };
            let request: AgentRequest = match serde_json::from_slice(&frame) {
                Ok(request) => request,
                Err(_) => {
                    drop(stream);
                    pipe = match crate::windows::Pipe::create(&endpoint.pipe) {
                        Ok(pipe) => pipe,
                        Err(_) => break,
                    };
                    continue;
                }
            };
            let request_id = request.request_id.clone();
            let valid = request.protocol == AGENT_CONTROL_PROTOCOL
                && request.session_id == endpoint.session_id
                && request.secret == endpoint.secret
                && request.command.validate().is_ok()
                && !request_id.is_empty()
                && request_id.len() <= 128;
            if !valid {
                let _ = write_frame(
                    &mut stream,
                    &serde_json::to_vec(&failure(request_id, "invalid_agent_request"))
                        .unwrap_or_default(),
                );
                drop(stream);
                pipe = match crate::windows::Pipe::create(&endpoint.pipe) {
                    Ok(pipe) => pipe,
                    Err(_) => break,
                };
                continue;
            }
            let (reply_tx, reply_rx) = mpsc::sync_channel(1);
            if calls
                .send(AgentCall {
                    request,
                    reply: reply_tx,
                })
                .is_err()
            {
                break;
            }
            let reply = reply_rx
                .recv_timeout(std::time::Duration::from_millis(u64::from(CALL_TIMEOUT_MS)))
                .unwrap_or_else(|_| failure(request_id, "agent_timeout"));
            let bytes = serde_json::to_vec(&reply).unwrap_or_default();
            if bytes.len() > MAX_FRAME || write_frame(&mut stream, &bytes).is_err() {
                drop(stream);
                pipe = match crate::windows::Pipe::create(&endpoint.pipe) {
                    Ok(pipe) => pipe,
                    Err(_) => break,
                };
                continue;
            }
            drop(stream);
            pipe = match crate::windows::Pipe::create(&endpoint.pipe) {
                Ok(pipe) => pipe,
                Err(_) => break,
            };
        }
    });
    Ok(receiver)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn command_validation_rejects_unsafe_navigation_and_missing_refs() {
        assert!(
            AgentCommand::Navigate {
                url: "file:///secret".into(),
                page_id: None
            }
            .validate()
            .is_err()
        );
        assert!(
            AgentCommand::Click {
                page_id: String::new(),
                element_ref: "x".into(),
                frame_id: None
            }
            .validate()
            .is_err()
        );
        assert!(
            AgentCommand::Fill {
                page_id: "p".into(),
                element_ref: "e".into(),
                value: "x".repeat(4097),
                frame_id: None
            }
            .validate()
            .is_err()
        );
    }

    #[test]
    fn listener_recovers_from_invalid_auth_and_serves_next_request() {
        let endpoint = AgentEndpoint {
            protocol: AGENT_CONTROL_PROTOCOL.into(),
            session_id: "session-test".into(),
            pipe: format!(r"\\.\pipe\kadasta-agent-test-{}", request_id()),
            secret: "secret-test".into(),
            runtime_pid: 1,
        };
        let calls = listen(&endpoint).unwrap();
        let mut invalid = endpoint.clone();
        invalid.secret = "wrong-secret".into();
        let rejected = request(&invalid, AgentCommand::Pages).unwrap();
        assert!(!rejected.ok);
        assert!(calls.try_recv().is_err());

        let valid_endpoint = endpoint.clone();
        let client =
            std::thread::spawn(move || request(&valid_endpoint, AgentCommand::Pages).unwrap());
        let call = calls
            .recv_timeout(std::time::Duration::from_secs(3))
            .unwrap();
        assert!(matches!(call.request.command, AgentCommand::Pages));
        call.reply
            .send(AgentReply {
                protocol: AGENT_PROTOCOL.into(),
                request_id: call.request.request_id.clone(),
                ok: true,
                result: serde_json::json!({"pages": []}),
                error: None,
            })
            .unwrap();
        assert!(client.join().unwrap().ok);
    }
}
