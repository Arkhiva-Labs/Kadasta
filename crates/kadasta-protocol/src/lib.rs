//! Private Stage 0 host/broker protocol, deliberately separate from agent commands.
use serde::{Deserialize, Serialize};
use std::io::{self, Read, Write};

pub const PROTOCOL: &str = "kadasta.host/0";
pub const BRIDGE_VERSION: u32 = 1;
pub const MAX_FRAME_BYTES: usize = 64 * 1024;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct HostInfo {
    pub product: String,
    pub version: String,
    pub build_id: String,
    pub source_revision: String,
    pub os: String,
    pub process_id: u32,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct PageInfo {
    pub page_id: String,
    pub owner: PageOwner,
    pub remote: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum PageOwner {
    Human,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
pub enum HostOperation {
    DescribeHost,
    ListPages,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub enum HostResult {
    HostInfo { host: HostInfo },
    Pages { pages: Vec<PageInfo> },
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(
    tag = "type",
    rename_all = "snake_case",
    rename_all_fields = "camelCase",
    deny_unknown_fields
)]
pub enum HostMessage {
    Hello {
        protocol: String,
        bridge_version: u32,
        host_boot_id: String,
    },
    Ping {
        id: String,
    },
    HostResult {
        id: String,
        result: HostResult,
    },
    Shutdown {
        id: String,
    },
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(
    tag = "type",
    rename_all = "snake_case",
    rename_all_fields = "camelCase",
    deny_unknown_fields
)]
pub enum BrokerMessage {
    Ready {
        protocol: String,
        bridge_version: u32,
        broker_version: String,
        broker_pid: u32,
        host_boot_id: String,
        capabilities: Vec<String>,
    },
    HostRequest {
        id: String,
        operation: HostOperation,
    },
    Pong {
        id: String,
    },
    HostAccepted {
        id: String,
        host_boot_id: String,
    },
    PagesAccepted {
        id: String,
        page_count: usize,
    },
    Stopped {
        id: String,
    },
    Error {
        code: String,
        message: String,
    },
}

pub fn valid_id(value: &str) -> bool {
    !value.is_empty()
        && value.len() <= 128
        && value
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
}

/// Clean EOF is allowed only between frames. Partial headers/payloads are errors.
pub fn read_frame(reader: &mut impl Read) -> io::Result<Option<Vec<u8>>> {
    let mut header = [0; 4];
    let mut offset = 0;
    while offset < header.len() {
        match reader.read(&mut header[offset..]) {
            Ok(0) if offset == 0 => return Ok(None),
            Ok(0) => {
                return Err(io::Error::new(
                    io::ErrorKind::UnexpectedEof,
                    "partial frame header",
                ));
            }
            Ok(count) => offset += count,
            Err(error) if error.kind() == io::ErrorKind::Interrupted => continue,
            Err(error) => return Err(error),
        }
    }
    let size = u32::from_le_bytes(header) as usize;
    if size == 0 || size > MAX_FRAME_BYTES {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "invalid frame length",
        ));
    }
    let mut payload = vec![0; size];
    reader.read_exact(&mut payload)?;
    Ok(Some(payload))
}

pub fn write_frame(writer: &mut impl Write, payload: &[u8]) -> io::Result<()> {
    if payload.is_empty() || payload.len() > MAX_FRAME_BYTES {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "invalid frame length",
        ));
    }
    writer.write_all(&(payload.len() as u32).to_le_bytes())?;
    writer.write_all(payload)?;
    writer.flush()
}

pub fn decode_host(payload: &[u8]) -> Result<HostMessage, serde_json::Error> {
    // Deserialize directly into strict types: duplicate/unknown fields are errors.
    serde_json::from_slice(payload)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;

    #[test]
    fn framing_distinguishes_eof_partial_and_oversized_messages() {
        assert!(read_frame(&mut Cursor::new([])).unwrap().is_none());
        for bytes in [
            vec![1],
            vec![1, 0, 0, 0],
            vec![0, 0, 0, 0],
            (MAX_FRAME_BYTES as u32 + 1).to_le_bytes().to_vec(),
        ] {
            assert!(read_frame(&mut Cursor::new(bytes)).is_err());
        }
    }

    #[test]
    fn reads_multiple_frames_without_consuming_the_next_header() {
        let mut data = Vec::new();
        write_frame(&mut data, br#"{"type":"ping","id":"one"}"#).unwrap();
        write_frame(&mut data, br#"{"type":"ping","id":"two"}"#).unwrap();
        let mut reader = Cursor::new(data);
        assert_eq!(
            decode_host(&read_frame(&mut reader).unwrap().unwrap()).unwrap(),
            HostMessage::Ping { id: "one".into() }
        );
        assert_eq!(
            decode_host(&read_frame(&mut reader).unwrap().unwrap()).unwrap(),
            HostMessage::Ping { id: "two".into() }
        );
        assert!(read_frame(&mut reader).unwrap().is_none());
    }

    #[test]
    fn strict_types_reject_duplicates_unknown_fields_and_invalid_utf8() {
        for bytes in [
            &br#"{"type":"ping","id":"one","id":"two"}"#[..],
            &br#"{"type":"ping","id":"one","trusted":true}"#[..],
            &br#"{"type":"eval","code":"anything"}"#[..],
            &br#"{"type":"host_result","id":"one","result":{"kind":"pages","pages":[],"script":"code"}}"#[..],
            &[0xff][..],
        ] { assert!(decode_host(bytes).is_err()); }
    }

    #[test]
    fn identity_bounds_are_explicit() {
        assert!(valid_id("host-123_abc"));
        assert!(!valid_id(""));
        assert!(!valid_id(&"a".repeat(129)));
        assert!(!valid_id("../other"));
    }
}
