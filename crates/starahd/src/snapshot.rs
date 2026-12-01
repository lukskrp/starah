//! `starahd --snapshot KIND OUT DESCRIPTION PRE COMMAND…`: takes a snapshot of the
//! people's home folders around an interactive session, as root in a transient
//! unit (starahd itself cannot see /home). KIND is "pre" or "post"; PRE is the pre
//! snapshot a post one closes ("-" for none); COMMAND is the configured snapper
//! command (`snapper -c home`). The snapshot's number is written to OUT.

use std::process::Command;

/// snapper's arguments for creating the snapshot.
pub fn create_args(kind: &str, description: &str, pre: &str) -> Vec<String> {
    let mut args: Vec<String> = [
        "create",
        "--type",
        kind,
        "--print-number",
        "--cleanup-algorithm",
        "number",
        "--description",
        description,
        "--userdata",
        "starah=session",
    ]
    .iter()
    .map(|s| s.to_string())
    .collect();
    if kind == "post" {
        args.push("--pre-number".into());
        args.push(pre.into());
    }
    args
}

pub fn main(args: &[String]) -> i32 {
    let [kind, out, description, pre, command @ ..] = args else {
        eprintln!("usage: starahd --snapshot pre|post OUT DESCRIPTION PRE COMMAND…");
        return 2;
    };
    if !matches!(kind.as_str(), "pre" | "post") || command.is_empty() {
        eprintln!("starahd --snapshot: bad arguments");
        return 2;
    }
    if kind == "post" && !pre.chars().all(|c| c.is_ascii_digit()) {
        eprintln!("starahd --snapshot: {pre:?} is not a snapshot number");
        return 2;
    }
    let output = Command::new(&command[0])
        .args(&command[1..])
        .args(create_args(kind, description, pre))
        .output();
    let output = match output {
        Ok(o) if o.status.success() => o,
        Ok(o) => {
            eprintln!(
                "starahd --snapshot: {} failed: {}",
                command[0],
                String::from_utf8_lossy(&o.stderr).trim()
            );
            return 1;
        }
        Err(e) => {
            eprintln!("starahd --snapshot: cannot run {}: {e}", command[0]);
            return 1;
        }
    };
    let number = String::from_utf8_lossy(&output.stdout).trim().to_string();
    if number.is_empty() || !number.chars().all(|c| c.is_ascii_digit()) {
        eprintln!("starahd --snapshot: unexpected output {number:?}");
        return 1;
    }
    let out = std::path::Path::new(out);
    if let Some(dir) = out.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    match std::fs::write(out, number) {
        Ok(()) => 0,
        Err(e) => {
            eprintln!("starahd --snapshot: cannot write {}: {e}", out.display());
            1
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn post_snapshots_close_their_pre() {
        let pre = create_args("pre", "Starah: claude in /home/alice/p", "-");
        assert!(!pre.contains(&"--pre-number".to_string()));
        assert_eq!(pre[..3], ["create", "--type", "pre"]);
        let post = create_args("post", "d", "41");
        assert_eq!(post[post.len() - 2..], ["--pre-number", "41"]);
    }
}
