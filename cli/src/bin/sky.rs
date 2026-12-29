use std::{
    env,
    ffi::OsString,
    io::{self, Write},
    os::unix::process::CommandExt,
    process::{Command, ExitCode},
};

const HELP: &str = "sky arch help [status|apps]
sky arch status [--json]

slikerachy · Arch-based guest

  help           Show these commands or help on a topic.
  status         Read system and daemon status on the guest's system bus.
  help status    Show status output and additional read-only system commands.
  help apps      Show how to launch desktop apps and use Flatpak.

Run these commands inside the guest.
";

const STATUS_HELP: &str = "sky arch status           Show guest OS, API and daemon version.
sky arch status --json    Emit the same result as a JSON object.

For more details, use these read-only guest commands:
  myosctl system info
  myosctl cpu info
  myosctl memory info
  myosctl storage list
";

const APPS_HELP: &str =
    "On a desktop image, open the applications menu (Super+Space) and choose an app.
Open Settings from the same menu when it is installed in that image.

Firefox is available on the desktop profile:
  firefox

If Flatpak compatibility is installed, list and run your installed apps:
  flatpak --user list --app
  flatpak run APP_ID

New downloads need an explicitly network-enabled guest. App compatibility and
available launchers depend on the image profile. This help installs nothing.
";

#[derive(Debug, PartialEq, Eq)]
enum Action {
    Help(&'static str),
    Status { json: bool },
}

fn parse(args: &[&str]) -> Result<Action, &'static str> {
    match args {
        [] | ["help" | "--help" | "-h"] | ["arch", "help" | "--help" | "-h"] => {
            Ok(Action::Help(HELP))
        }
        ["arch", "help", "status"] | ["arch", "status", "--help" | "-h"] => {
            Ok(Action::Help(STATUS_HELP))
        }
        ["arch", "help", "apps"] => Ok(Action::Help(APPS_HELP)),
        ["arch", "status"] => Ok(Action::Status { json: false }),
        ["arch", "status", "--json"] => Ok(Action::Status { json: true }),
        _ => Err("unknown command or arguments; see: sky arch help"),
    }
}

fn args_error(message: &str) -> ExitCode {
    eprintln!("sky: {message}");
    ExitCode::from(2)
}

fn main() -> ExitCode {
    let raw: Vec<OsString> = env::args_os().skip(1).collect();
    let Some(args) = raw
        .iter()
        .map(|value| value.to_str())
        .collect::<Option<Vec<_>>>()
    else {
        return args_error("arguments must be UTF-8; see: sky arch help");
    };
    match parse(&args) {
        Ok(Action::Help(text)) => match io::stdout().lock().write_all(text.as_bytes()) {
            Ok(()) => ExitCode::SUCCESS,
            Err(e) if e.kind() == io::ErrorKind::BrokenPipe => ExitCode::SUCCESS,
            Err(_) => ExitCode::FAILURE,
        },
        Ok(Action::Status { json }) => {
            let mut command = Command::new("/usr/bin/myosctl");
            command.arg("status");
            if json {
                command.arg("--json");
            }
            let _ = command.exec();
            eprintln!("sky: could not start the installed guest myosctl");
            ExitCode::from(3)
        }
        Err(message) => args_error(message),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn exact_help_and_aliases() {
        for args in [&["arch", "help"][..], &["--help"], &["arch", "-h"]] {
            assert_eq!(parse(args), Ok(Action::Help(HELP)));
        }
        assert_eq!(
            parse(&["arch", "help", "status"]),
            Ok(Action::Help(STATUS_HELP))
        );
        assert_eq!(
            parse(&["arch", "help", "apps"]),
            Ok(Action::Help(APPS_HELP))
        );
    }

    #[test]
    fn status_passes_only_the_optional_json_flag() {
        assert_eq!(
            parse(&["arch", "status"]),
            Ok(Action::Status { json: false })
        );
        assert_eq!(
            parse(&["arch", "status", "--json"]),
            Ok(Action::Status { json: true })
        );
        assert!(parse(&["arch", "status", "--bus-address=custom"]).is_err());
        assert!(parse(&["arch", "help", "unknown"]).is_err());
        assert!(parse(&["arch", "status", "--json", "--json"]).is_err());
    }
}
