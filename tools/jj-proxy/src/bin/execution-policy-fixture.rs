use jj_proxy::execution_policy;
use std::env;
use std::fs;
use std::io::{ErrorKind, Read};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let root = env::temp_dir().join(format!("jj-proxy-policy-{}", std::process::id()));
    let repo = root.join("repo");
    let git = repo.join(".git");
    let jj_repo = repo.join(".jj/repo");
    let trusted = root.join("trusted");
    let trusted_bin = trusted.join("bin");
    let config = root.join("jj-config");
    let socket = root.join("sandbox-proxy");
    let secrets = root.join("secrets");
    fs::create_dir_all(&git)?;
    fs::create_dir_all(&jj_repo)?;
    fs::create_dir_all(&trusted_bin)?;
    fs::create_dir_all(&config)?;
    fs::write(config.join("existing-repository"), "prepared")?;
    fs::create_dir_all(&socket)?;
    fs::create_dir_all(&secrets)?;
    fs::write(secrets.join("github-token"), "owned-test-token")?;

    let working_file = repo.join("working-file");
    fs::write(&working_file, "old")?;
    fs::write(git.join("metadata"), "old")?;
    env::set_var("JJ_PROXY_GIT_DIR", &git);
    env::set_var("JJ_PROXY_COMMON_DIR", &git);
    env::set_var("JJ_PROXY_JJ_REPO", &jj_repo);
    let paths = execution_policy::PolicyPaths {
        source: &root, work: None,
        trusted: &trusted,
        trusted_bin: &trusted_bin,
        config: &config,
        socket: &socket,
        secrets: &secrets,
    };
    let repo_name = repo.to_str().ok_or("non-UTF-8 repository path")?;
    if env::args().nth(1).as_deref() == Some("inspect") {
        execution_policy::install_inspect_with_paths(repo_name, &paths)?;
    } else {
        execution_policy::install_with_paths(repo_name, &paths)?;
    }

    match env::args().nth(1).as_deref() {
        Some("worktree") => {
            fs::remove_file(&working_file)?;
            fs::write(&working_file, "new")?;
            fs::write(git.join("metadata"), "new")?;
        }
        Some("random") => {
            let mut bytes = [0; 32];
            fs::File::open("/dev/urandom")?.read_exact(&mut bytes)?;
            match fs::OpenOptions::new().write(true).open("/dev/urandom") {
                Err(error) if error.kind() == ErrorKind::PermissionDenied => {}
                Err(error) => return Err(error.into()),
                Ok(_) => return Err("policy allowed writing to the random device".into()),
            }
        }
        Some("credential") => {
            if fs::read_to_string(secrets.join("github-token"))? != "owned-test-token" {
                return Err("policy could not read the GitHub credential".into());
            }
            match fs::write(secrets.join("github-token"), "changed") {
                Err(error) if error.kind() == ErrorKind::PermissionDenied => {}
                Err(error) => return Err(error.into()),
                Ok(()) => return Err("policy allowed writing the GitHub credential".into()),
            }
        }
        Some("outside") => match fs::write(root.join("outside-repository"), "no") {
            Err(error) if error.kind() == ErrorKind::PermissionDenied => {}
            Err(error) => return Err(error.into()),
            Ok(()) => return Err("policy allowed a write outside the repository".into()),
        },
        Some("inspect") => {
            if fs::read_to_string(config.join("existing-repository"))? != "prepared" {
                return Err("inspection policy could not read prepared configuration".into());
            }
            for path in [&working_file, &git.join("metadata"), &jj_repo.join("metadata")] {
                match fs::write(path, "no") {
                    Err(error) if error.kind() == ErrorKind::PermissionDenied => {}
                    Err(error) => return Err(error.into()),
                    Ok(()) => return Err("inspection policy allowed repository writes".into()),
                }
            }
            fs::write(socket.join("scratch"), "temporary work")?;
            match fs::write(config.join("new-repository"), "no") {
                Err(error) if error.kind() == ErrorKind::PermissionDenied => {}
                Err(error) => return Err(error.into()),
                Ok(()) => return Err("inspection policy allowed configuration writes".into()),
            }
        }
        _ => return Err("expected worktree, outside, random, credential, or inspect mode".into()),
    }
    Ok(())
}
