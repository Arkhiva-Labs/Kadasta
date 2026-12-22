use crate::protocol::{AgentCommand, AgentEndpoint, LinkConfig, Role};
use serde::Deserialize;
use serde_json::{Map, Value, json};
use std::{
    fs,
    io::{self, Read},
    path::{Path, PathBuf},
    time::{SystemTime, UNIX_EPOCH},
};

const MAX_STATUS: u64 = 64 * 1024;
const MAX_CONTEXT: u64 = 128 * 1024;
const PROTOCOL: &str = "kadasta.agent/1";

fn invalid(message: impl Into<String>) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidInput, message.into())
}

#[cfg(windows)]
fn reject_reparse(path: &Path) -> io::Result<()> {
    use std::os::windows::fs::MetadataExt;
    for parent in path.ancestors() {
        if let Ok(metadata) = fs::symlink_metadata(parent) {
            if metadata.file_attributes() & 0x400 != 0 {
                return Err(invalid("Agent paths cannot contain reparse points"));
            }
        }
    }
    Ok(())
}

#[cfg(not(windows))]
fn reject_reparse(_path: &Path) -> io::Result<()> {
    Ok(())
}

fn session_path(value: &str) -> io::Result<PathBuf> {
    let path = PathBuf::from(value);
    if !path.is_absolute() {
        return Err(invalid("--session must be an absolute path"));
    }
    reject_reparse(&path)?;
    let path = fs::canonicalize(path).map_err(|_| invalid("Session directory does not exist"))?;
    reject_reparse(&path)?;
    if !path.is_dir() {
        return Err(invalid("Session path must be a directory"));
    }
    Ok(path)
}

fn bounded_json(path: &Path, max: u64, hint: &str) -> io::Result<(Value, u64)> {
    let metadata = fs::metadata(path).map_err(|_| invalid(hint))?;
    if metadata.len() > max {
        return Err(invalid("Agent snapshot is too large"));
    }
    let age_ms = metadata.modified().ok().and_then(age_ms).unwrap_or(0);
    let bytes = bounded_bytes(path, max)?;
    serde_json::from_slice(&bytes)
        .map(|value| (value, age_ms))
        .map_err(|_| invalid("Agent snapshot is not valid JSON"))
}

fn bounded_bytes(path: &Path, max: u64) -> io::Result<Vec<u8>> {
    reject_reparse(path)?;
    let mut bytes = Vec::new();
    fs::File::open(path)
        .map_err(io::Error::other)?
        .take(max + 1)
        .read_to_end(&mut bytes)
        .map_err(io::Error::other)?;
    if bytes.len() as u64 > max {
        return Err(invalid("Agent snapshot is too large"));
    }
    Ok(bytes)
}

fn age_ms(time: SystemTime) -> Option<u64> {
    Some(
        SystemTime::now()
            .duration_since(time)
            .ok()?
            .as_millis()
            .min(u128::from(u64::MAX)) as u64,
    )
}

fn context_age_ms(captured_at_unix_ms: u64) -> Option<u64> {
    if captured_at_unix_ms == 0 || captured_at_unix_ms > 8_640_000_000_000_000 {
        return None;
    }
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .ok()?
        .as_millis();
    Some(
        now.saturating_sub(u128::from(captured_at_unix_ms))
            .min(u128::from(u64::MAX)) as u64,
    )
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct SessionMarker {
    stage: u32,
    profile_policy: String,
}

fn validate_session(session: &Path, require_user: bool) -> io::Result<PathBuf> {
    let marker: SessionMarker = serde_json::from_slice(&bounded_bytes(
        &session.join("kadasta-session.json"),
        16 * 1024,
    )?)
    .map_err(|_| invalid("Invalid Kadasta session marker"))?;
    if marker.stage != 1
        || !matches!(
            marker.profile_policy.as_str(),
            "separate-persistent-explicit-login" | "shared-persistent-human-agent"
        )
    {
        return Err(invalid("Refusing a foreign Kadasta session"));
    }
    if !require_user {
        return Ok(session.join("user-profile"));
    }
    reject_reparse(&session.join("user-profile"))?;
    let profile = fs::canonicalize(session.join("user-profile"))
        .map_err(|_| invalid("User profile is missing"))?;
    reject_reparse(&profile)?;
    if require_user {
        let config: LinkConfig = serde_json::from_slice(&bounded_bytes(
            &profile.join("kadasta-profile.json"),
            16 * 1024,
        )?)
        .map_err(|_| invalid("Invalid user profile marker"))?;
        if config.stage != 1
            || config.role != Role::User
            || fs::canonicalize(&config.profile).ok().as_deref() != Some(profile.as_path())
        {
            return Err(invalid("User profile is not owned by this Kadasta session"));
        }
    }
    Ok(profile)
}

fn status_value(session: &Path) -> io::Result<Value> {
    let (report, age) = bounded_json(
        &session.join("runtime-status.json"),
        MAX_STATUS,
        "Runtime status is unavailable",
    )?;
    let worker = report
        .get("worker")
        .ok_or_else(|| invalid("Runtime status has no worker snapshot"))?;
    let stage = report.get("stage").and_then(Value::as_u64);
    let session_id = report.get("sessionId").and_then(Value::as_str);
    let runtime_pid = report.get("runtimePid").and_then(Value::as_u64);
    let manager_state = report.get("state").and_then(Value::as_str);
    let worker_state = worker.get("state").and_then(Value::as_str);
    let page_count = worker.get("pageCount").and_then(Value::as_u64);
    let headless = worker.get("headless").and_then(Value::as_bool);
    let generation = worker.get("generation").and_then(Value::as_u64);
    let valid_worker_states = [
        "standby",
        "starting",
        "connected",
        "ready",
        "stopping",
        "stopped_by_user",
        "disconnected",
        "unavailable",
        "registration_failed",
        "protocol_failed",
        "closed",
        "stopped",
        "start_failed",
    ];
    if stage != Some(1)
        || !session_id.is_some_and(|value| !value.is_empty() && value.len() <= 128)
        || runtime_pid.is_none_or(|value| value == 0)
        || !matches!(manager_state, Some("running" | "stopped"))
        || !worker_state.is_some_and(|value| valid_worker_states.contains(&value))
        || page_count.is_none_or(|value| value > 64)
        || headless.is_none()
        || generation.is_none()
    {
        return Err(invalid(
            "Runtime status has an invalid manager or worker snapshot",
        ));
    }
    let field = |object: &Value, key: &str| object.get(key).cloned().unwrap_or(Value::Null);
    Ok(json!({
        "protocol": PROTOCOL,
        "source": "manager_report",
        "capturedAt": report.get("capturedAt").cloned().unwrap_or(Value::Null),
        "ageMs": age,
        "liveStateVerified": false,
        "capabilities": ["worker_status", "shared_page_context", "worker_start", "worker_stop", "pages", "navigate", "observe", "click", "fill", "shared_profile"],
        "sessionId": field(&report, "sessionId"),
        "runtimePid": field(&report, "runtimePid"),
        "managerState": field(&report, "state"),
        "sharedProfile": report.get("sharedProfile").and_then(Value::as_bool).unwrap_or(false),
        "worker": {
            "state": field(worker, "state"),
            "pageCount": field(worker, "pageCount"),
            "headless": field(worker, "headless"),
            "generation": field(worker, "generation"),
            "agentDispatchEnabled": report.get("agentDispatchEnabled").and_then(Value::as_bool).unwrap_or(false)
                && manager_state == Some("running") && worker_state == Some("ready")
                && (headless == Some(true) || report.get("sharedProfile").and_then(Value::as_bool) == Some(true)),
        }
    }))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ContextFile {
    version: u32,
    kind: String,
    #[serde(rename = "capturedAt")]
    captured_at: String,
    #[serde(rename = "capturedAtUnixMs")]
    captured_at_unix_ms: u64,
    room: ContextRoom,
    page: ContextPage,
    scope: ContextScope,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ContextRoom {
    id: String,
    name: String,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ContextPage {
    url: String,
    title: String,
    text: String,
    controls: Vec<ContextControl>,
    #[serde(rename = "omittedFrames")]
    omitted_frames: u32,
    truncated: bool,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ContextControl {
    role: String,
    label: String,
    disabled: bool,
    #[serde(rename = "inputType")]
    input_type: Option<String>,
    url: Option<String>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ContextScope {
    #[serde(rename = "topLevelOnly")]
    top_level_only: bool,
    #[serde(rename = "formValuesIncluded")]
    form_values_included: bool,
    #[serde(rename = "readOnly")]
    read_only: bool,
}

fn safe_url(url: &str) -> bool {
    let authority = url.split('/').nth(2).unwrap_or("");
    (url.starts_with("http://") || url.starts_with("https://"))
        && !url.is_empty()
        && !url.chars().any(char::is_whitespace)
        && !authority.is_empty()
        && !url.contains(['?', '#'])
        && !authority.contains('@')
}

fn utf16_len(value: &str) -> usize {
    value.encode_utf16().count()
}

fn context_value(session: &Path) -> io::Result<Value> {
    let (raw, _file_age) = bounded_json(
        &session.join("user-profile/kadasta-agent-context.json"),
        MAX_CONTEXT,
        "Agent context is unavailable; click Copy page for agent first",
    )?;
    let context: ContextFile = serde_json::from_value(raw)
        .map_err(|_| invalid("Invalid agent context; click Copy page for agent first"))?;
    if context.version != 1
        || context.kind != "kadasta.page-context"
        || context.captured_at.is_empty()
        || utf16_len(&context.captured_at) > 64
        || context_age_ms(context.captured_at_unix_ms).is_none()
        || !safe_url(&context.page.url)
        || context.room.id.is_empty()
        || !context.room.id.is_ascii()
        || utf16_len(&context.room.id) > 80
        || utf16_len(&context.room.name) == 0
        || utf16_len(&context.room.name) > 48
        || utf16_len(&context.page.url) > 2048
        || utf16_len(&context.page.title) > 512
        || utf16_len(&context.page.text) > 12_000
        || context.page.controls.len() > 100
        || !context.scope.top_level_only
        || context.scope.form_values_included
        || !context.scope.read_only
    {
        return Err(invalid(
            "Invalid or unsafe agent context; click Copy page for agent first",
        ));
    }
    for control in &context.page.controls {
        if utf16_len(&control.role) > 32
            || utf16_len(&control.label) > 240
            || control
                .input_type
                .as_ref()
                .is_some_and(|v| utf16_len(v) > 32)
            || control.url.as_ref().is_some_and(|url| !safe_url(url))
        {
            return Err(invalid("Agent context control exceeds safety bounds"));
        }
    }
    Ok(
        json!({ "protocol": PROTOCOL, "operation": "context", "ageMs": context_age_ms(context.captured_at_unix_ms).unwrap_or(0), "context": context_to_json(context) }),
    )
}

fn context_to_json(context: ContextFile) -> Value {
    let controls = context
        .page
        .controls
        .into_iter()
        .map(|control| {
            let mut value = Map::from_iter([
                ("role".into(), Value::String(control.role)),
                ("label".into(), Value::String(control.label)),
                ("disabled".into(), Value::Bool(control.disabled)),
            ]);
            if let Some(input_type) = control.input_type {
                value.insert("inputType".into(), Value::String(input_type));
            }
            if let Some(url) = control.url {
                value.insert("url".into(), Value::String(url));
            }
            Value::Object(value)
        })
        .collect::<Vec<_>>();
    json!({ "version": context.version, "kind": context.kind, "capturedAt": context.captured_at, "capturedAtUnixMs": context.captured_at_unix_ms, "room": {"id": context.room.id, "name": context.room.name}, "page": {"url": context.page.url, "title": context.page.title, "text": context.page.text, "controls": controls, "omittedFrames": context.page.omitted_frames, "truncated": context.page.truncated}, "scope": {"topLevelOnly":true,"formValuesIncluded":false,"readOnly":true} })
}

fn stdin_bytes(limit: u64) -> io::Result<Vec<u8>> {
    let mut bytes = Vec::new();
    io::stdin().lock().take(limit + 1).read_to_end(&mut bytes)?;
    if bytes.len() as u64 > limit {
        return Err(invalid("Agent stdin exceeds the input limit"));
    }
    Ok(bytes)
}

fn live_command(operation: &str, args: &[&str]) -> io::Result<AgentCommand> {
    if operation == "request" {
        if !args.is_empty() {
            return Err(invalid("agent request takes its command as JSON on stdin"));
        }
        return serde_json::from_slice(&stdin_bytes(64 * 1024)?)
            .map_err(|_| invalid("Invalid agent command JSON"));
    }
    let mut page = None;
    let mut url = None;
    let mut element_ref = None;
    let mut frame = None;
    let mut role = None;
    let mut name = None;
    let mut form = None;
    let mut checked = None;
    let mut option_label = None;
    let mut option_indexes = None;
    let mut use_stdin = false;
    let mut index = 0;
    while index < args.len() {
        let target = match args[index] {
            "--page" => &mut page,
            "--url" => &mut url,
            "--ref" => &mut element_ref,
            "--frame" => &mut frame,
            "--role" => &mut role,
            "--name" => &mut name,
            "--form" => &mut form,
            "--checked" => &mut checked,
            "--option-label" => &mut option_label,
            "--option-indexes" => &mut option_indexes,
            "--stdin" if !use_stdin => {
                use_stdin = true;
                index += 1;
                continue;
            }
            _ => return Err(invalid("Unknown or duplicate agent argument")),
        };
        index += 1;
        if target.is_some() || index == args.len() {
            return Err(invalid("Missing or duplicate agent argument"));
        }
        *target = Some(args[index].to_owned());
        index += 1;
    }
    let invalid_flags = match operation {
        "navigate" => {
            frame.is_some()
                || role.is_some()
                || name.is_some()
                || form.is_some()
                || checked.is_some()
                || option_label.is_some()
                || option_indexes.is_some()
        }
        "observe" => {
            url.is_some()
                || element_ref.is_some()
                || role.is_some()
                || name.is_some()
                || form.is_some()
                || checked.is_some()
                || option_label.is_some()
                || option_indexes.is_some()
                || use_stdin
        }
        "click" => {
            url.is_some()
                || role.is_some()
                || name.is_some()
                || form.is_some()
                || checked.is_some()
                || option_label.is_some()
                || option_indexes.is_some()
                || use_stdin
        }
        "fill" => {
            url.is_some()
                || role.is_some()
                || name.is_some()
                || form.is_some()
                || checked.is_some()
                || option_label.is_some()
                || option_indexes.is_some()
                || !use_stdin
        }
        "select" => {
            url.is_some()
                || role.is_some()
                || name.is_some()
                || form.is_some()
                || checked.is_some()
                || use_stdin
        }
        "check" | "set-checked" => {
            url.is_some()
                || role.is_some()
                || name.is_some()
                || form.is_some()
                || option_label.is_some()
                || option_indexes.is_some()
                || use_stdin
        }
        "find" => {
            url.is_some()
                || element_ref.is_some()
                || checked.is_some()
                || option_label.is_some()
                || option_indexes.is_some()
                || use_stdin
        }
        "start" | "stop" | "pages" => {
            url.is_some()
                || page.is_some()
                || element_ref.is_some()
                || frame.is_some()
                || role.is_some()
                || name.is_some()
                || form.is_some()
                || checked.is_some()
                || option_label.is_some()
                || option_indexes.is_some()
                || use_stdin
        }
        _ => false,
    };
    if invalid_flags {
        return Err(invalid("Agent argument is not valid for this operation"));
    }
    let option_indexes = option_indexes
        .map(|value| {
            if value.is_empty() {
                return Ok(Vec::new());
            }
            value
                .split(',')
                .map(|part| {
                    part.parse::<u32>()
                        .map_err(|_| invalid("Invalid --option-indexes"))
                })
                .collect::<io::Result<Vec<_>>>()
        })
        .transpose()?;
    let command = match operation {
        "start" if args.is_empty() => AgentCommand::Start,
        "stop" if args.is_empty() => AgentCommand::Stop,
        "pages" if args.is_empty() => AgentCommand::Pages,
        "navigate" if element_ref.is_none() && !use_stdin => AgentCommand::Navigate {
            page_id: page,
            url: url.ok_or_else(|| invalid("navigate requires --url"))?,
        },
        "observe" if url.is_none() && element_ref.is_none() && !use_stdin => {
            AgentCommand::Observe {
                page_id: page,
                frame_id: frame,
            }
        }
        "click" if url.is_none() && !use_stdin => AgentCommand::Click {
            page_id: page.ok_or_else(|| invalid("click requires --page"))?,
            element_ref: element_ref.ok_or_else(|| invalid("click requires --ref"))?,
            frame_id: frame,
        },
        "fill" if url.is_none() && use_stdin => AgentCommand::Fill {
            page_id: page.ok_or_else(|| invalid("fill requires --page"))?,
            element_ref: element_ref.ok_or_else(|| invalid("fill requires --ref"))?,
            value: String::from_utf8(stdin_bytes(16 * 1024)?)
                .map_err(|_| invalid("Fill stdin must be UTF-8"))?,
            frame_id: frame,
        },
        "select" if url.is_none() && !use_stdin => AgentCommand::Select {
            page_id: page.ok_or_else(|| invalid("select requires --page"))?,
            element_ref: element_ref.ok_or_else(|| invalid("select requires --ref"))?,
            frame_id: frame,
            option_label,
            option_indexes,
        },
        "check" | "set-checked" if url.is_none() && !use_stdin => AgentCommand::Check {
            page_id: page.ok_or_else(|| invalid("check requires --page"))?,
            element_ref: element_ref.ok_or_else(|| invalid("check requires --ref"))?,
            frame_id: frame,
            checked: checked
                .ok_or_else(|| invalid("check requires --checked true|false"))?
                .parse()
                .map_err(|_| invalid("check requires --checked true|false"))?,
        },
        "find" if url.is_none() && !use_stdin => AgentCommand::Find {
            page_id: page,
            frame_id: frame,
            role: role.ok_or_else(|| invalid("find requires --role"))?,
            name: name.ok_or_else(|| invalid("find requires --name"))?,
            form_name: form,
        },
        _ => {
            return Err(invalid(
                "Use start, stop, pages, navigate, observe, click, fill, select, check, find, or request",
            ));
        }
    };
    command.validate()?;
    Ok(command)
}

pub fn run(args: &[String]) -> io::Result<()> {
    if args.is_empty() || (args.len() == 1 && (args[0] == "--help" || args[0] == "help")) {
        println!(
            "Usage: kadasta-runtime agent <status|context|start|stop|pages|navigate|observe|click|fill|select|check|find|request> --session <absolute-path>\n\
          navigate: --url HTTP(S)-URL [--page PAGE_ID]\n\
          observe/click/fill: optional --frame FRAME_ID\n\
          click: --page PAGE_ID --ref ELEMENT_REF\n\
          fill: --page PAGE_ID --ref ELEMENT_REF --stdin (UTF-8 value)\n\
          select: --page PAGE_ID --ref ELEMENT_REF (--option-label LABEL|--option-indexes 0,1)\n\
          check: --page PAGE_ID --ref ELEMENT_REF --checked true|false\n\
          find: --role ROLE --name NAME [--form FORM]\n\
          capabilities: worker_status,shared_page_context,semantic_dom,semantic_forms\n\
          request: strict command JSON on stdin; no selectors or script evaluation"
        );
        return Ok(());
    }
    let mut remaining = Vec::new();
    let mut session_arg = None;
    let mut index = 1;
    while index < args.len() {
        if args[index] == "--session" {
            index += 1;
            if session_arg.is_some() || index == args.len() {
                return Err(invalid("Missing or duplicate --session"));
            }
            session_arg = Some(args[index].as_str());
        } else {
            remaining.push(args[index].as_str());
        }
        index += 1;
    }
    let session =
        session_path(session_arg.ok_or_else(|| invalid("Use --session <absolute-path>"))?)?;
    let value = match args[0].as_str() {
        "status" => {
            if !remaining.is_empty() {
                return Err(invalid("status takes only --session"));
            }
            validate_session(&session, false)?;
            status_value(&session)?
        }
        "context" => {
            if !remaining.is_empty() {
                return Err(invalid("context takes only --session"));
            }
            validate_session(&session, true)?;
            context_value(&session)?
        }
        operation => {
            validate_session(&session, false)?;
            let command = live_command(operation, &remaining)?;
            command.validate()?;
            let endpoint: AgentEndpoint = serde_json::from_slice(&bounded_bytes(
                &session.join("kadasta-agent-control.json"), 16 * 1024,
            ).map_err(|_| invalid("Agent endpoint unavailable; start Kadasta's normal runtime session first"))?)
                .map_err(|_| invalid("Invalid agent endpoint"))?;
            let reply = crate::agent_control::request(&endpoint, command)?;
            println!(
                "{}",
                serde_json::to_string(&reply).map_err(io::Error::other)?
            );
            if !reply.ok {
                return Err(invalid(
                    reply.error.unwrap_or_else(|| "agent_request_failed".into()),
                ));
            }
            return Ok(());
        }
    };
    println!(
        "{}",
        serde_json::to_string(&value).map_err(io::Error::other)?
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn cli_aliases_accept_documented_arguments_and_reject_ambiguous_flags() {
        assert!(matches!(
            live_command("start", &[]).unwrap(),
            AgentCommand::Start
        ));
        let command = live_command(
            "navigate",
            &[
                "--url",
                "https://example.test/?email=a@b.test",
                "--page",
                "page-1",
            ],
        )
        .unwrap();
        assert!(matches!(
            command,
            AgentCommand::Navigate {
                page_id: Some(_),
                ..
            }
        ));
        assert!(matches!(
            live_command("observe", &[]).unwrap(),
            AgentCommand::Observe {
                page_id: None,
                frame_id: None
            }
        ));
        assert!(matches!(
            live_command("click", &["--page", "page-1", "--ref", "element-1"]).unwrap(),
            AgentCommand::Click { .. }
        ));
        assert!(matches!(
            live_command("select", &["--page", "page-1", "--ref", "element-1", "--option-indexes", ""]).unwrap(),
            AgentCommand::Select { option_indexes: Some(indexes), .. } if indexes.is_empty()
        ));
        assert!(
            live_command(
                "navigate",
                &["--url", "https://example.test", "--frame", "frame-1"]
            )
            .is_err()
        );
        for (operation, args) in [
            ("click", vec!["--ref", "e"]),
            ("observe", vec!["--page", "p", "--page", "q"]),
            ("fill", vec!["--page", "p", "--ref", "e"]),
            ("start", vec!["--page", "p"]),
            (
                "find",
                vec!["--role", "textbox", "--name", "Email", "--checked", "true"],
            ),
            (
                "select",
                vec!["--page", "p", "--ref", "e", "--role", "option"],
            ),
        ] {
            assert!(live_command(operation, &args).is_err());
        }
    }
    #[test]
    fn urls_reject_query_fragment_and_credentials() {
        assert!(safe_url("https://example.test/a"));
        assert!(!safe_url("https://u:p@example.test/a"));
        assert!(!safe_url("https://example.test/a?q=1"));
        assert!(!safe_url("https://example.test/a#x"));
        assert!(!safe_url("https://example .test/a"));
    }

    #[test]
    fn bounds_match_javascript_utf16_units_and_unknown_fields_fail_closed() {
        assert_eq!(utf16_len("😀"), 2);
        assert_eq!(utf16_len(&"😀".repeat(256)), 512);
        let unknown = r#"{
          "version":1,"kind":"kadasta.page-context","capturedAt":"2026-01-01T00:00:00Z","capturedAtUnixMs":1,
          "room":{"id":"r","name":"Main"},"page":{"url":"https://example.test","title":"","text":"","controls":[],"omittedFrames":0,"truncated":false},
          "scope":{"topLevelOnly":true,"formValuesIncluded":false,"readOnly":true},"formValues":{"secret":"x"}
        }"#;
        assert!(serde_json::from_str::<ContextFile>(unknown).is_err());
    }

    #[test]
    fn context_age_uses_capture_timestamp_not_fresh_file_mtime() {
        let root =
            std::env::temp_dir().join(format!("kadasta-agent-context-{}", std::process::id()));
        let profile = root.join("user-profile");
        fs::create_dir_all(&profile).unwrap();
        let captured = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_millis()
            .saturating_sub(10_000) as u64;
        let context = serde_json::json!({
            "version": 1, "kind": "kadasta.page-context", "capturedAt": "2026-01-01T00:00:00Z", "capturedAtUnixMs": captured,
            "room": {"id": "room-1", "name": "Main"},
            "page": {"url": "https://example.test", "title": "Title", "text": "Text", "controls": [], "omittedFrames": 0, "truncated": false},
            "scope": {"topLevelOnly": true, "formValuesIncluded": false, "readOnly": true}
        });
        let path = profile.join("kadasta-agent-context.json");
        fs::write(&path, serde_json::to_vec(&context).unwrap()).unwrap();
        let output = context_value(&root).unwrap();
        let age = output.get("ageMs").and_then(Value::as_u64).unwrap();
        assert!(age >= 9_000, "age was {age}ms");
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn status_session_validation_does_not_require_user_profile() {
        let root =
            std::env::temp_dir().join(format!("kadasta-agent-status-{}", std::process::id()));
        fs::create_dir_all(&root).unwrap();
        fs::write(
            root.join("kadasta-session.json"),
            br#"{"stage":1,"profilePolicy":"separate-persistent-explicit-login"}"#,
        )
        .unwrap();
        assert!(validate_session(&root, false).is_ok());
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn help_and_invalid_operation_are_bounded() {
        assert!(run(&["--help".into()]).is_ok());
        assert!(run(&["observe".into(), "--session".into(), "C:\\missing".into()]).is_err());
    }
}
