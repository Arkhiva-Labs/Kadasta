//! Stage 0 session state. No task grants, agent listener, script execution or browser mutations.
use kadasta_protocol::{
    BRIDGE_VERSION, BrokerMessage, HostMessage, HostOperation, HostResult, PROTOCOL, valid_id,
};

#[derive(Default)]
pub struct Session {
    boot: Option<String>,
    pending_host: bool,
    pending_pages: bool,
}

pub struct Transition {
    pub messages: Vec<BrokerMessage>,
    pub stop: bool,
    pub failed: bool,
}

fn failure(code: &str, message: &str) -> Transition {
    Transition {
        messages: vec![BrokerMessage::Error {
            code: code.into(),
            message: message.into(),
        }],
        stop: true,
        failed: true,
    }
}

impl Session {
    pub fn receive(&mut self, message: HostMessage) -> Transition {
        if let HostMessage::Hello {
            protocol,
            bridge_version,
            host_boot_id,
        } = message
        {
            if self.boot.is_some() {
                return failure("UNEXPECTED_HELLO", "Session already negotiated");
            }
            if protocol != PROTOCOL || bridge_version != BRIDGE_VERSION {
                return failure(
                    "PROTOCOL_MISMATCH",
                    "Host and broker protocol versions differ",
                );
            }
            if !valid_id(&host_boot_id) {
                return failure("INVALID_ID", "Invalid host boot ID");
            }
            self.boot = Some(host_boot_id.clone());
            self.pending_host = true;
            self.pending_pages = true;
            return Transition {
                messages: vec![
                    BrokerMessage::Ready {
                        protocol: PROTOCOL.into(),
                        bridge_version: BRIDGE_VERSION,
                        broker_version: env!("CARGO_PKG_VERSION").into(),
                        broker_pid: std::process::id(),
                        host_boot_id,
                        capabilities: vec![
                            "describe_host".into(),
                            "list_pages".into(),
                            "ping".into(),
                        ],
                    },
                    BrokerMessage::HostRequest {
                        id: "host-description-1".into(),
                        operation: HostOperation::DescribeHost,
                    },
                    BrokerMessage::HostRequest {
                        id: "host-pages-1".into(),
                        operation: HostOperation::ListPages,
                    },
                ],
                stop: false,
                failed: false,
            };
        }
        let Some(boot) = self.boot.as_ref() else {
            return failure("HANDSHAKE_REQUIRED", "Hello must be the first message");
        };
        let messages = match message {
            HostMessage::Ping { id } if valid_id(&id) => vec![BrokerMessage::Pong { id }],
            HostMessage::Shutdown { id } if valid_id(&id) => {
                return Transition {
                    messages: vec![BrokerMessage::Stopped { id }],
                    stop: true,
                    failed: false,
                };
            }
            HostMessage::HostResult {
                id,
                result: HostResult::HostInfo { host },
            } if self.pending_host && id == "host-description-1" => {
                if host.product.is_empty()
                    || host.product.len() > 64
                    || host.version.is_empty()
                    || host.version.len() > 64
                    || host.build_id.len() > 64
                    || host.source_revision.len() > 128
                    || host.os.len() > 32
                    || host.process_id == 0
                {
                    return failure("INVALID_HOST", "Invalid host description");
                }
                self.pending_host = false;
                vec![BrokerMessage::HostAccepted {
                    id,
                    host_boot_id: boot.clone(),
                }]
            }
            HostMessage::HostResult {
                id,
                result: HostResult::Pages { pages },
            } if self.pending_pages && id == "host-pages-1" => {
                let mut ids = std::collections::HashSet::new();
                if pages.len() > 64
                    || pages
                        .iter()
                        .any(|page| !valid_id(&page.page_id) || !ids.insert(&page.page_id))
                {
                    return failure("INVALID_PAGES", "Invalid page summary");
                }
                self.pending_pages = false;
                vec![BrokerMessage::PagesAccepted {
                    id,
                    page_count: pages.len(),
                }]
            }
            _ => {
                return failure(
                    "UNEXPECTED_MESSAGE",
                    "Invalid or unsolicited session message",
                );
            }
        };
        Transition {
            messages,
            stop: false,
            failed: false,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn hello() -> HostMessage {
        HostMessage::Hello {
            protocol: PROTOCOL.into(),
            bridge_version: BRIDGE_VERSION,
            host_boot_id: "boot-test".into(),
        }
    }

    #[test]
    fn handshake_binds_boot_and_issues_only_fixed_host_requests() {
        let mut state = Session::default();
        let result = state.receive(hello());
        assert!(!result.stop);
        assert_eq!(result.messages.len(), 3);
        assert!(
            matches!(&result.messages[0], BrokerMessage::Ready { host_boot_id, .. } if host_boot_id == "boot-test")
        );
        assert!(state.receive(hello()).failed);
    }
    #[test]
    fn mismatches_and_pre_handshake_commands_stop_the_session() {
        assert!(
            Session::default()
                .receive(HostMessage::Ping { id: "ping".into() })
                .failed
        );
        assert!(
            Session::default()
                .receive(HostMessage::Hello {
                    protocol: "wrong".into(),
                    bridge_version: BRIDGE_VERSION,
                    host_boot_id: "boot".into()
                })
                .failed
        );
        assert!(
            Session::default()
                .receive(HostMessage::Hello {
                    protocol: PROTOCOL.into(),
                    bridge_version: BRIDGE_VERSION + 1,
                    host_boot_id: "boot".into()
                })
                .failed
        );
    }
    #[test]
    fn unsolicited_and_replayed_host_results_are_rejected() {
        let mut state = Session::default();
        state.receive(hello());
        let message = HostMessage::HostResult {
            id: "host-pages-1".into(),
            result: HostResult::Pages { pages: vec![] },
        };
        assert!(!state.receive(message.clone()).failed);
        assert!(state.receive(message).failed);
    }
    #[test]
    fn ping_and_shutdown_have_explicit_outcomes() {
        let mut state = Session::default();
        state.receive(hello());
        assert!(
            matches!(&state.receive(HostMessage::Ping { id: "ping".into() }).messages[0], BrokerMessage::Pong { id } if id == "ping")
        );
        let stop = state.receive(HostMessage::Shutdown { id: "stop".into() });
        assert!(stop.stop && !stop.failed);
    }
}
