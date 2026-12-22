#[cfg(windows)]
mod agent;
#[cfg(windows)]
mod agent_control;
mod protocol;
#[cfg(windows)]
mod runtime;
#[cfg(windows)]
mod windows;

fn main() -> std::process::ExitCode {
    #[cfg(windows)]
    let result = {
        let args = std::env::args().skip(1).collect::<Vec<_>>();
        if args.first().is_some_and(|arg| arg == "agent") {
            agent::run(&args[1..])
        } else {
            runtime::run()
        }
    };
    #[cfg(not(windows))]
    let result: std::io::Result<()> = Err(std::io::Error::other(
        "This slice qualifies native Windows only",
    ));
    match result {
        Ok(()) => std::process::ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("kadasta-runtime: {error}");
            std::process::ExitCode::FAILURE
        }
    }
}
