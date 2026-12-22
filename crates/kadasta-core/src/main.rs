use kadasta_core::Session;
use kadasta_protocol::{BrokerMessage, decode_host, read_frame, write_frame};
use std::{io, process::ExitCode, sync::mpsc, thread};

enum Input {
    Message(kadasta_protocol::HostMessage),
    Eof,
    Invalid,
    WriteFailed,
}

fn run() -> Result<(), &'static str> {
    if std::env::args().skip(1).collect::<Vec<_>>() != ["--stdio"] {
        return Err("Use kadasta-core --stdio; no network listener exists");
    }
    let (input_tx, input_rx) = mpsc::sync_channel(8);
    let (output_tx, output_rx) = mpsc::sync_channel::<BrokerMessage>(8);
    let writer_errors = input_tx.clone();
    let writer = thread::spawn(move || {
        let mut stdout = io::stdout().lock();
        for message in output_rx {
            let Ok(bytes) = serde_json::to_vec(&message) else {
                let _ = writer_errors.send(Input::WriteFailed);
                return;
            };
            if write_frame(&mut stdout, &bytes).is_err() {
                let _ = writer_errors.send(Input::WriteFailed);
                return;
            }
        }
    });
    thread::spawn(move || {
        let mut stdin = io::stdin().lock();
        loop {
            let event = match read_frame(&mut stdin) {
                Ok(Some(bytes)) => match decode_host(&bytes) {
                    Ok(message) => Input::Message(message),
                    Err(_) => Input::Invalid,
                },
                Ok(None) => Input::Eof,
                Err(_) => Input::Invalid,
            };
            let terminal = !matches!(&event, Input::Message(_));
            if input_tx.send(event).is_err() || terminal {
                break;
            }
        }
    });
    let mut session = Session::default();
    let mut failed = false;
    for event in input_rx {
        match event {
            Input::Message(message) => {
                let transition = session.receive(message);
                for message in transition.messages {
                    output_tx
                        .send(message)
                        .map_err(|_| "Output pump unavailable")?;
                }
                if transition.stop {
                    failed = transition.failed;
                    break;
                }
            }
            Input::Eof => break,
            Input::Invalid => {
                let _ = output_tx.send(BrokerMessage::Error {
                    code: "INVALID_MESSAGE".into(),
                    message: "Invalid framed host message".into(),
                });
                failed = true;
                break;
            }
            Input::WriteFailed => return Err("Output pipe failed"),
        }
    }
    drop(output_tx);
    writer.join().map_err(|_| "Output pump failed")?;
    if failed {
        Err("Session rejected")
    } else {
        Ok(())
    }
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(message) => {
            eprintln!("kadasta-core: {message}");
            ExitCode::FAILURE
        }
    }
}
