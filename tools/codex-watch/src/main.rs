mod codex;
mod json;

use std::env;
use std::io::{self, BufRead, BufReader, ErrorKind, IsTerminal, Write};
use std::process::{Child, Command, ExitCode, Stdio};

use codex::Formatter;

const VERSION: &str = env!("CARGO_PKG_VERSION");

#[derive(Debug, PartialEq, Eq)]
enum Mode {
    Local {
        events_path: String,
    },
    Remote {
        events_path: String,
        user: String,
        host: String,
    },
}

#[derive(Debug, PartialEq, Eq)]
enum CliAction {
    Run(Mode),
    Help,
    Version,
}

fn usage(program: &str) -> String {
    format!(
        "Usage:\n  {program} <job_dir>\n  {program} <job_dir> <user> <host>\n\n\
         Stream and format Codex events.jsonl in real time (tail -f style).\n\
         Accepts either 1 argument (local job directory) or 3 arguments (remote job directory, SSH user, SSH host)."
    )
}

fn resolve_events_path(input: &str) -> String {
    let trimmed = input.trim_end_matches('/');
    if trimmed.is_empty() {
        return "/events.jsonl".to_string();
    }
    if trimmed.ends_with("/events.jsonl") || trimmed == "events.jsonl" {
        trimmed.to_string()
    } else {
        format!("{trimmed}/events.jsonl")
    }
}

fn parse_args<I>(args: I) -> Result<CliAction, String>
where
    I: IntoIterator<Item = String>,
{
    let mut iter = args.into_iter();
    let program = iter.next().unwrap_or_else(|| "codex-watch".to_string());
    let rest: Vec<String> = iter.collect();

    if rest.len() == 1 {
        match rest[0].as_str() {
            "-h" | "--help" => return Ok(CliAction::Help),
            "-V" | "--version" => return Ok(CliAction::Version),
            _ => {}
        }
    }

    match rest.len() {
        1 => Ok(CliAction::Run(Mode::Local {
            events_path: resolve_events_path(&rest[0]),
        })),
        3 => Ok(CliAction::Run(Mode::Remote {
            events_path: resolve_events_path(&rest[0]),
            user: rest[1].clone(),
            host: rest[2].clone(),
        })),
        _ => Err(usage(&program)),
    }
}

fn posix_shell_quote(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    out.push('\'');
    for ch in s.chars() {
        if ch == '\'' {
            out.push_str("'\\''");
        } else {
            out.push(ch);
        }
    }
    out.push('\'');
    out
}

fn spawn_stream(mode: &Mode) -> io::Result<Child> {
    match mode {
        Mode::Local { events_path } => Command::new("tail")
            .args(["-n", "+1", "-F", "--", events_path])
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit())
            .spawn(),
        Mode::Remote {
            events_path,
            user,
            host,
        } => {
            let target = format!("{user}@{host}");
            let remote_cmd = format!("tail -n +1 -F -- {}", posix_shell_quote(events_path));
            Command::new("ssh")
                .args(["--", &target, &remote_cmd])
                .stdin(Stdio::inherit())
                .stdout(Stdio::piped())
                .stderr(Stdio::inherit())
                .spawn()
        }
    }
}

fn run(mode: Mode) -> ExitCode {
    let color = io::stdout().is_terminal() && env::var_os("NO_COLOR").is_none();
    let mut child = match spawn_stream(&mode) {
        Ok(c) => c,
        Err(err) => {
            eprintln!("codex-watch: failed to start stream: {err}");
            return ExitCode::from(1);
        }
    };

    let stdout_pipe = match child.stdout.take() {
        Some(p) => p,
        None => {
            let _ = child.kill();
            let _ = child.wait();
            eprintln!("codex-watch: failed to capture stream stdout");
            return ExitCode::from(1);
        }
    };

    let mut reader = BufReader::new(stdout_pipe);
    let mut out = io::BufWriter::new(io::stdout().lock());
    let mut formatter = Formatter::new(color);
    let mut line = String::new();
    let mut broken_pipe = false;

    loop {
        line.clear();
        match reader.read_line(&mut line) {
            Ok(0) => break,
            Ok(_) => {
                if let Some(rendered) = formatter.format_line(&line) {
                    if let Err(err) = writeln!(out, "{rendered}").and_then(|_| out.flush()) {
                        if err.kind() == ErrorKind::BrokenPipe {
                            broken_pipe = true;
                            break;
                        }
                        eprintln!("codex-watch: write error: {err}");
                        break;
                    }
                }
            }
            Err(err) => {
                eprintln!("codex-watch: read error: {err}");
                break;
            }
        }
    }

    if broken_pipe {
        let _ = child.kill();
        let _ = child.wait();
        return ExitCode::SUCCESS;
    }

    match child.wait() {
        Ok(status) if status.success() => ExitCode::SUCCESS,
        Ok(status) => ExitCode::from(status.code().unwrap_or(1) as u8),
        Err(_) => ExitCode::from(1),
    }
}

fn main() -> ExitCode {
    let program = env::args()
        .next()
        .unwrap_or_else(|| "codex-watch".to_string());
    match parse_args(env::args()) {
        Ok(CliAction::Help) => {
            println!("{}", usage(&program));
            ExitCode::SUCCESS
        }
        Ok(CliAction::Version) => {
            println!("codex-watch {VERSION}");
            ExitCode::SUCCESS
        }
        Ok(CliAction::Run(mode)) => run(mode),
        Err(msg) => {
            eprintln!("{msg}");
            ExitCode::from(2)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn s(v: &str) -> String {
        v.to_string()
    }

    #[test]
    fn resolves_dir_and_direct_events_paths() {
        assert_eq!(
            resolve_events_path("/tmp/xz-codex-mcp-0/f86c2bf856bf/"),
            "/tmp/xz-codex-mcp-0/f86c2bf856bf/events.jsonl"
        );
        assert_eq!(
            resolve_events_path("/tmp/xz-codex-mcp-0/f86c2bf856bf"),
            "/tmp/xz-codex-mcp-0/f86c2bf856bf/events.jsonl"
        );
        assert_eq!(
            resolve_events_path("/tmp/xz-codex-mcp-0/f86c2bf856bf/events.jsonl"),
            "/tmp/xz-codex-mcp-0/f86c2bf856bf/events.jsonl"
        );
    }

    #[test]
    fn enforces_one_or_three_positional_args() {
        assert_eq!(
            parse_args([s("codex-watch"), s("/tmp/job/")]),
            Ok(CliAction::Run(Mode::Local {
                events_path: s("/tmp/job/events.jsonl"),
            }))
        );
        assert_eq!(
            parse_args([s("codex-watch"), s("/tmp/job/"), s("root"), s("10.0.0.1")]),
            Ok(CliAction::Run(Mode::Remote {
                events_path: s("/tmp/job/events.jsonl"),
                user: s("root"),
                host: s("10.0.0.1"),
            }))
        );
        assert!(parse_args([s("codex-watch")]).is_err());
        assert!(parse_args([s("codex-watch"), s("/tmp/job/"), s("root")]).is_err());
        assert!(parse_args([s("codex-watch"), s("/tmp/job/"), s("a"), s("b"), s("c")]).is_err());
    }

    #[test]
    fn quotes_posix_paths_safely() {
        assert_eq!(posix_shell_quote("/tmp/a b/c'd"), "'/tmp/a b/c'\\''d'");
    }
}
