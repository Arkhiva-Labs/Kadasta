use serde::{Deserialize, Serialize};

pub const PROTOCOL: &str = "kadasta.runtime/0";
pub const AGENT_CONTROL_PROTOCOL: &str = "kadasta.agent-control/1";
pub const AGENT_PROTOCOL: &str = "kadasta.agent/1";

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Role {
    User,
    Worker,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct LinkConfig {
    pub stage: u32,
    pub role: Role,
    pub session_id: String,
    pub pipe: String,
    pub secret: String,
    pub profile: String,
    pub headless: bool,
    pub monitor_smoke: bool,
    #[serde(default)]
    pub monitor_cycle_smoke: bool,
    #[serde(default)]
    pub shared_profile: bool,
}

#[derive(Debug, Serialize, Deserialize)]
#[serde(
    tag = "type",
    rename_all = "snake_case",
    rename_all_fields = "camelCase",
    deny_unknown_fields
)]
pub enum HostMessage {
    Hello {
        protocol: String,
        role: Role,
        host_boot_id: String,
        host_pid: u32,
        headless: bool,
    },
    Status {
        page_count: u32,
        monitor_present: bool,
    },
    MonitorAction {
        action: MonitorAction,
    },
    Closing,
    AgentResult {
        request_id: String,
        ok: bool,
        result: serde_json::Value,
        error: Option<String>,
    },
    SharedWorkerStatus {
        state: String,
        generation: u64,
        page_count: u32,
    },
}

#[derive(Debug, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MonitorAction {
    StartWorker,
    StopWorker,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SharedWorkerAction {
    StartWorker,
    StopWorker,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(
    tag = "op",
    rename_all = "camelCase",
    rename_all_fields = "camelCase",
    deny_unknown_fields
)]
pub enum AgentCommand {
    Start,
    Stop,
    Pages,
    Navigate {
        url: String,
        page_id: Option<String>,
    },
    Observe {
        page_id: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        frame_id: Option<String>,
    },
    Click {
        page_id: String,
        element_ref: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        frame_id: Option<String>,
    },
    Fill {
        page_id: String,
        element_ref: String,
        value: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        frame_id: Option<String>,
    },
    Select {
        page_id: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        frame_id: Option<String>,
        element_ref: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        option_label: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        option_indexes: Option<Vec<u32>>,
    },
    Check {
        page_id: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        frame_id: Option<String>,
        element_ref: String,
        checked: bool,
    },
    Find {
        #[serde(skip_serializing_if = "Option::is_none")]
        page_id: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        frame_id: Option<String>,
        role: String,
        name: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        form_name: Option<String>,
    },
}

impl AgentCommand {
    pub fn validate(&self) -> std::io::Result<()> {
        fn id(value: &str) -> bool {
            !value.is_empty()
                && value.len() <= 128
                && value
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_'))
        }
        fn url(value: &str) -> bool {
            let lower = value.to_ascii_lowercase();
            let authority = value
                .split_once("://")
                .map(|(_, rest)| rest.split(['/', '?', '#']).next().unwrap_or(""))
                .unwrap_or("");
            (lower.starts_with("http://") || lower.starts_with("https://"))
                && value.encode_utf16().count() <= 8192
                && !value.chars().any(|c| c.is_control() || c.is_whitespace())
                && !authority.is_empty()
                && !authority.contains('@')
        }
        match self {
            Self::Navigate {
                url: target,
                page_id,
            } => {
                if !url(target) || page_id.as_deref().is_some_and(|value| !id(value)) {
                    return Err(std::io::Error::other("invalid_agent_command"));
                }
            }
            Self::Observe { page_id, frame_id } => {
                if page_id.as_deref().is_some_and(|value| !id(value))
                    || frame_id.as_deref().is_some_and(|value| !id(value))
                {
                    return Err(std::io::Error::other("invalid_agent_command"));
                }
            }
            Self::Click {
                page_id,
                element_ref,
                frame_id,
            } => {
                if !id(page_id)
                    || !id(element_ref)
                    || frame_id.as_deref().is_some_and(|value| !id(value))
                {
                    return Err(std::io::Error::other("invalid_agent_command"));
                }
            }
            Self::Fill {
                page_id,
                element_ref,
                value,
                frame_id,
            } => {
                if !id(page_id)
                    || !id(element_ref)
                    || frame_id.as_deref().is_some_and(|value| !id(value))
                    || value.encode_utf16().count() > 4096
                {
                    return Err(std::io::Error::other("invalid_agent_command"));
                }
            }
            Self::Select {
                page_id,
                frame_id,
                element_ref,
                option_label,
                option_indexes,
            } => {
                let label = option_label.is_some();
                let indexes = option_indexes.is_some();
                let valid_indexes = option_indexes.as_ref().is_some_and(|xs| {
                    xs.len() <= 32
                        && xs.iter().all(|x| *x <= 999)
                        && xs.iter().enumerate().all(|(i, x)| !xs[..i].contains(x))
                });
                if !id(page_id)
                    || !id(element_ref)
                    || frame_id.as_deref().is_some_and(|v| !id(v))
                    || label == indexes
                    || option_label
                        .as_deref()
                        .is_some_and(|v| v.is_empty() || v.encode_utf16().count() > 240)
                    || (indexes && !valid_indexes)
                {
                    return Err(std::io::Error::other("invalid_agent_command"));
                }
            }
            Self::Check {
                page_id,
                frame_id,
                element_ref,
                ..
            } => {
                if !id(page_id) || !id(element_ref) || frame_id.as_deref().is_some_and(|v| !id(v)) {
                    return Err(std::io::Error::other("invalid_agent_command"));
                }
            }
            Self::Find {
                page_id,
                frame_id,
                role,
                name,
                form_name,
            } => {
                if page_id.as_deref().is_some_and(|v| !id(v))
                    || frame_id.as_deref().is_some_and(|v| !id(v))
                    || role.is_empty()
                    || role.len() > 64
                    || !role.bytes().all(|b| {
                        b.is_ascii() && (b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
                    })
                    || name.trim().is_empty()
                    || name.encode_utf16().count() > 240
                    || form_name
                        .as_deref()
                        .is_some_and(|v| v.trim().is_empty() || v.encode_utf16().count() > 240)
                {
                    return Err(std::io::Error::other("invalid_agent_command"));
                }
            }
            Self::Start | Self::Stop | Self::Pages => {}
        }
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct AgentEndpoint {
    pub protocol: String,
    pub session_id: String,
    pub pipe: String,
    pub secret: String,
    pub runtime_pid: u32,
}

#[derive(Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct AgentRequest {
    pub protocol: String,
    pub request_id: String,
    pub session_id: String,
    pub secret: String,
    pub command: AgentCommand,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct AgentReply {
    pub protocol: String,
    pub request_id: String,
    pub ok: bool,
    pub result: serde_json::Value,
    pub error: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct TaskStatus {
    pub state: String,
    pub worker_pid: Option<u32>,
    pub headless: bool,
    pub profile_label: String,
    pub page_count: u32,
    pub agent_dispatch_enabled: bool,
    #[serde(default)]
    pub shared_profile: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(
    tag = "type",
    rename_all = "snake_case",
    rename_all_fields = "camelCase",
    deny_unknown_fields
)]
pub enum ManagerMessage {
    Ready {
        protocol: String,
        role: Role,
        session_id: String,
    },
    TaskStatus {
        task: TaskStatus,
    },
    AgentRequest {
        request_id: String,
        deadline_unix_ms: u64,
        command: AgentCommand,
    },
    SharedWorkerAction {
        action: SharedWorkerAction,
        generation: u64,
    },
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn private_messages_reject_unknown_duplicate_and_arbitrary_commands() {
        for payload in [
            r#"{"type":"monitor_action","action":"eval"}"#,
            r#"{"type":"status","pageCount":1,"monitorPresent":false,"url":"secret"}"#,
            r#"{"type":"status","pageCount":1,"pageCount":2,"monitorPresent":false}"#,
        ] {
            assert!(serde_json::from_str::<HostMessage>(payload).is_err());
        }
        assert!(
            serde_json::from_str::<HostMessage>(
                r#"{"type":"monitor_action","action":"stop_worker"}"#
            )
            .is_ok()
        );
        assert!(
            serde_json::from_str::<HostMessage>(
                r#"{"type":"monitor_action","action":"start_worker"}"#
            )
            .is_ok()
        );
    }

    #[test]
    fn agent_messages_are_strict_and_correlated() {
        let request = ManagerMessage::AgentRequest {
            request_id: "r1".into(),
            deadline_unix_ms: 10,
            command: AgentCommand::Pages,
        };
        let value = serde_json::to_value(request).unwrap();
        assert_eq!(value["type"], "agent_request");
        assert_eq!(value["command"]["op"], "pages");
        assert!(serde_json::from_str::<HostMessage>(r#"{"type":"agent_result","requestId":"r1","ok":true,"result":{},"error":null,"secret":"x"}"#).is_err());
    }

    #[test]
    fn agent_commands_match_the_native_camel_case_contract() {
        for payload in [
            r#"{"op":"navigate","url":"https://example.test/a","pageId":"page-1"}"#,
            r#"{"op":"observe","pageId":"page-1"}"#,
            r#"{"op":"click","pageId":"page-1","elementRef":"doc-element"}"#,
            r#"{"op":"fill","pageId":"page-1","elementRef":"doc-element","value":"世界😀"}"#,
        ] {
            let command: AgentCommand = serde_json::from_str(payload).unwrap();
            command.validate().unwrap();
            assert_eq!(
                serde_json::to_value(command).unwrap(),
                serde_json::from_str::<serde_json::Value>(payload).unwrap()
            );
        }
        assert!(
            serde_json::from_str::<AgentCommand>(
                r#"{"op":"click","page_id":"p","element_ref":"e"}"#
            )
            .is_err()
        );
        assert!(
            serde_json::from_str::<AgentCommand>(
                r#"{"op":"fill","pageId":"p","elementRef":"e","value":"x","script":"eval"}"#
            )
            .is_err()
        );
        for payload in [
            r#"{"op":"select","pageId":"p","elementRef":"e","optionLabel":"Blue"}"#,
            r#"{"op":"select","pageId":"p","elementRef":"e","optionIndexes":[]}"#,
            r#"{"op":"check","pageId":"p","elementRef":"e","checked":true}"#,
            r#"{"op":"find","role":"textbox","name":"Email"}"#,
        ] {
            let command: AgentCommand = serde_json::from_str(payload).unwrap();
            command.validate().unwrap();
            assert_eq!(
                serde_json::to_value(command).unwrap(),
                serde_json::from_str::<serde_json::Value>(payload).unwrap()
            );
        }
        assert!(serde_json::from_str::<AgentCommand>(r#"{"op":"select","pageId":"p","elementRef":"e","optionLabel":"x","optionIndexes":[0]}"#).unwrap().validate().is_err());
        for payload in [
            r#"{"op":"find","role":"textbox","name":"   "}"#,
            r#"{"op":"find","role":"textbox","name":"Email","formName":"  "}"#,
        ] {
            assert!(
                serde_json::from_str::<AgentCommand>(payload)
                    .unwrap()
                    .validate()
                    .is_err()
            );
        }
    }
}
