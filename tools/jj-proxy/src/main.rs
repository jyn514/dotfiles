#[path = "../../../libexec/bounded-process.rs"]
mod bounded_process;
mod push;
use color_eyre::eyre::{bail, eyre, Result, WrapErr};
use jj_proxy::{execution_policy, policy, workspaces::{self, Workspace}, SOURCE_ROOT, WORK_ROOT};
#[allow(deprecated)]
use nix::fcntl::{flock, FlockArg};
use serde::{Deserialize, Serialize};
use nix::fcntl::{openat, OFlag};
use nix::sys::resource::{setrlimit, Resource};
use nix::sys::signal::Signal;
#[cfg(test)]
use nix::sys::signal::kill;
use nix::sys::stat::Mode;
use nix::unistd::{dup, fchdir, setsid};
#[cfg(test)]
use nix::unistd::Pid;
use std::env;
use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Write};
use std::net::Shutdown;
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd, RawFd};
use std::os::unix::fs::PermissionsExt;
use std::os::unix::net::{UnixListener, UnixStream};
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

const DEFAULT_SOCKET: &str = "/run/sandbox-proxy/socket";
const TRUSTED_PROXY: &str = "/trusted/bin/jj-proxy";
const TRUSTED_JJ_CONFIG: &str = "/trusted/jj.toml";
const PROTOCOL_VERSION: u8 = 3;

fn socket_path() -> String {
    std::env::var("SANDBOX_PROXY_SOCKET").unwrap_or_else(|_| DEFAULT_SOCKET.to_owned())
}
const CONFIG_HOME: &str = "/tmp/jj-config";
const TEMP_HOME: &str = "/run/sandbox-proxy/jj-tmp";
const GITHUB_TOKEN: &str = "/run/secrets/github-token";
const MAX_REQUEST: usize = 1 << 20;
const MAX_OUTPUT: usize = 8 << 20;
const TIMEOUT: Duration = Duration::from_secs(120);

#[derive(Clone, Copy, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
enum RequestMode { Mutate, Inspect }

impl Default for RequestMode { fn default() -> Self { Self::Mutate } }

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    version: u8,
    #[serde(default)]
    mode: RequestMode,
    cwd: String,
    argv: Vec<String>,
    #[serde(default)]
    agent_split: Option<AgentSplit>,
    #[serde(default)]
    user: Option<String>,
    #[serde(default)]
    email: Option<String>,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Response { version: u8, exit: i32, stdout: String, stderr: String }

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct AgentSplit { patch: String, message: String, revision: String }

fn read_frame(stream: &mut UnixStream, limit: usize) -> io::Result<Vec<u8>> {
    let mut header = [0; 4];
    stream.read_exact(&mut header)?;
    let length = u32::from_be_bytes(header) as usize;
    if length > limit {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "message is too large"));
    }
    let mut body = vec![0; length];
    stream.read_exact(&mut body)?;
    Ok(body)
}

fn write_frame(stream: &mut UnixStream, body: &[u8]) -> io::Result<()> {
    let length = u32::try_from(body.len()).map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "message is too large"))?;
    stream.write_all(&length.to_be_bytes())?;
    stream.write_all(body)
}

fn require_eof(stream: &mut UnixStream) -> io::Result<()> {
    let mut trailing = [0u8; 1];
    match stream.read(&mut trailing)? {
        0 => Ok(()),
        _ => Err(io::Error::new(io::ErrorKind::InvalidData, "trailing bytes after request")),
    }
}

#[cfg(test)]
fn prepare_jj_config(repo: &str, scope: &str, jj: &Path, trusted_config: &Path, config_home: &Path) -> Result<()> {
    prepare_jj_config_deadline(repo, scope, jj, trusted_config, config_home, Instant::now() + TIMEOUT)
}

fn prepare_jj_config_deadline(repo: &str, scope: &str, jj: &Path, trusted_config: &Path, config_home: &Path, deadline: Instant) -> Result<()> {
    let mut command = Command::new(jj);
    command.arg("--config-file").arg(trusted_config)
        .args(["--repository", repo, "--ignore-working-copy", "config", "path", scope])
        .env_clear().env("HOME", "/nonexistent").env("XDG_CONFIG_HOME", config_home)
        .stdin(Stdio::null());
    // SAFETY: setsid is async-signal-safe and captures no shared state.
    unsafe { command.pre_exec(|| setsid().map(|_| ()).map_err(|error| io::Error::from_raw_os_error(error as i32))); }
    let (status, _, stderr) = run_bounded(&mut command, deadline).wrap_err("cannot initialize per-repository Jujutsu config")?;
    if status == 124 {
        return Err(io::Error::new(io::ErrorKind::TimedOut, "per-repository Jujutsu config deadline exceeded").into());
    }
    if status != 0 {
        bail!("cannot initialize per-repository Jujutsu config: jj exited with {status}: {}", String::from_utf8_lossy(&stderr[..stderr.len().min(8192)]).trim());
    }
    Ok(())
}

fn seed_inspection_config(config_id_path: &Path, kind: &str, config_home: &Path) -> Result<bool> {
    let config_id = match fs::read_to_string(config_id_path) {
        Ok(id) => id,
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(false),
        Err(error) => return Err(error).wrap_err("cannot read inspection repository config ID"),
    };
    if config_id.len() != 20 || !config_id.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        bail!("invalid inspection repository config ID");
    }
    let config_dir = config_home.join("jj").join(kind).join(config_id);
    fs::create_dir_all(&config_dir).wrap_err("cannot create inspection config cache")?;
    let metadata = config_dir.join("metadata.binpb");
    if !metadata.exists() {
        // An empty protobuf is a valid ConfigMetadata with no previous path.
        // Pinned jj fills in the path without rewriting the repo's config-id.
        fs::write(&metadata, []).wrap_err("cannot seed inspection config metadata")?;
    }
    Ok(true)
}

#[cfg(test)]
fn prepare_inspection_config(workspace: &Path, jj: &Path, trusted_config: &Path, config_home: &Path) -> Result<()> {
    prepare_inspection_config_deadline(workspace, jj, trusted_config, config_home, Instant::now() + TIMEOUT)
}

fn prepare_inspection_config_deadline(workspace: &Path, jj: &Path, trusted_config: &Path, config_home: &Path, deadline: Instant) -> Result<()> {
    let jj_dir = workspace.join(".jj");
    let repo_dir = workspaces::backing_repo(workspace)?;
    let repo_has_config = seed_inspection_config(&repo_dir.join("config-id"), "repos", config_home)?;
    let workspace_has_config = seed_inspection_config(&jj_dir.join("workspace-config-id"), "workspaces", config_home)?;
    let workspace = workspace.to_str().ok_or_else(|| eyre!("non-UTF-8 workspace path"))?;
    if repo_has_config {
        prepare_jj_config_deadline(workspace, "--repo", jj, trusted_config, config_home, deadline)?;
    }
    if workspace_has_config {
        prepare_jj_config_deadline(workspace, "--workspace", jj, trusted_config, config_home, deadline)?;
    }
    Ok(())
}

fn open_cwd(root: RawFd, path: &str, source: &Path) -> Result<OwnedFd> {
    if path.contains('\0') || !Path::new(path).starts_with(source) {
        bail!("cwd is outside the mounted workspace roots");
    }
    // Protocol v3 carries canonical absolute paths, not a mode-dependent namespace.
    if Path::new(path).components().any(|part| matches!(part, std::path::Component::ParentDir | std::path::Component::CurDir))
        || path.split('/').any(|part| part == "." || part == "..") || path.contains("//") || (Path::new(path) != source && path.ends_with('/')) {
        bail!("cwd must be canonical absolute");
    }
    let mut current = dup_owned(root)?;
    for component in Path::new(path).strip_prefix(source).unwrap().to_str().unwrap().split('/').filter(|part| !part.is_empty()) {
        let next = openat(Some(current.as_raw_fd()), component,
            OFlag::O_RDONLY | OFlag::O_DIRECTORY | OFlag::O_NOFOLLOW | OFlag::O_CLOEXEC,
            Mode::empty()).wrap_err_with(|| format!("invalid cwd component {component:?}"))?;
        // SAFETY: openat returned a fresh owned descriptor.
        current = unsafe { OwnedFd::from_raw_fd(next) };
    }
    Ok(current)
}

fn dup_owned(fd: RawFd) -> Result<OwnedFd> {
    // SAFETY: dup returns a fresh owned descriptor.
    Ok(unsafe { OwnedFd::from_raw_fd(dup(fd)?) })
}

#[cfg(test)]
fn jj_command() -> Command {
    Runtime::trusted().command(None)
}

#[cfg(test)]
fn agent_jj_command(user: &str, email: &str) -> Command {
    Runtime::trusted().command(Some((user, email)))
}

fn workspace_for(path: &Path) -> Option<&Path> {
    path.ancestors().find(|ancestor| ancestor.join(".jj").is_dir())
}

fn select_repository<'a>(request: &Request, workspaces: &'a [Workspace], source_root: &Path, work_root: Option<&Path>, selector: Option<&str>) -> Result<(PathBuf, Option<&'a Workspace>)> {
    let invocation = Path::new(&request.cwd);
    let target = match selector {
        Some(value) => fs::canonicalize(invocation.join(value)).wrap_err("cannot resolve repository selector")?,
        None => invocation.to_path_buf(),
    };
    let admitted = |path: &Path| path.starts_with(source_root) || work_root.is_some_and(|root| path.starts_with(root));
    if !admitted(&target) { bail!("repository selector is outside the mounted workspace roots"); }
    let workspace = workspace_for(&target).ok_or_else(|| eyre!("repository selector is not inside a Jujutsu workspace"))?;
    if !admitted(workspace) { bail!("repository workspace is outside the mounted workspace roots"); }
    let authority = if matches!(request.mode, RequestMode::Inspect) { None }
        else { workspaces::authority_for(workspace, workspaces)? };
    Ok((workspace.to_path_buf(), authority))
}

#[cfg(test)]
fn author_update_command(user: &str, email: &str) -> Command {
    let mut command = agent_jj_command(user, email);
    command.args(["metaedit", "--update-author", "-r", "@", "--quiet"]);
    command
}


fn trusted_environment(temporary_directory: &str) -> Vec<(&str, &str)> {
    vec![
        ("PATH", "/trusted/bin"),
        ("HOME", "/nonexistent"), ("XDG_CONFIG_HOME", CONFIG_HOME),
        ("TMPDIR", temporary_directory),
        ("PAGER", "false"), ("GIT_PAGER", "false"), ("EDITOR", "false"),
        ("VISUAL", "false"), ("GIT_CONFIG_NOSYSTEM", "1"),
        ("GIT_CONFIG_GLOBAL", "/dev/null"), ("GIT_TERMINAL_PROMPT", "0"),
        ("GIT_CONFIG_COUNT", "2"), ("GIT_CONFIG_KEY_0", "core.excludesFile"),
        ("GIT_CONFIG_VALUE_0", "/trusted/gitignore"),
        ("GIT_CONFIG_KEY_1", "credential.https://github.com.helper"),
        ("GIT_CONFIG_VALUE_1", "/trusted/bin/github-credential"),
        ("RUST_BACKTRACE", "1"),
    ]
}

fn command_environment<'a>(
    identity: Option<(&'a str, &'a str)>,
    temporary_directory: &'a str,
) -> Vec<(&'a str, &'a str)> {
    let mut environment = trusted_environment(temporary_directory);
    if let Some((user, email)) = identity {
        environment.extend([("JJ_USER", user), ("JJ_EMAIL", email)]);
    }
    environment
}

/// Request framing requires shutdown(Write), so read EOF/RDHUP is normal.
/// Only a full Unix-stream disconnect or socket error cancels a queued request.
fn check_peer(peer: Option<&UnixStream>) -> Result<()> {
    let Some(peer) = peer else { return Ok(()); };
    let mut descriptor = nix::libc::pollfd { fd: peer.as_raw_fd(), events: 0, revents: 0 };
    loop {
        // SAFETY: descriptor is a live single pollfd, and timeout zero cannot block.
        let status = unsafe { nix::libc::poll(&mut descriptor, 1, 0) };
        if status < 0 {
            let error = io::Error::last_os_error();
            if error.kind() == io::ErrorKind::Interrupted { continue; }
            return Err(error).wrap_err("cannot check request peer");
        }
        if descriptor.revents & (nix::libc::POLLHUP | nix::libc::POLLERR | nix::libc::POLLNVAL) != 0 {
            bail!("request canceled: peer disconnected before mutation");
        }
        return Ok(());
    }
}

/// Open, don't create: the launcher owns persistent inode identity across services.
fn acquire_lock(path: &Path, deadline: Instant) -> Result<File> {
    acquire_lock_checked(path, deadline, || Ok(()))
}

fn acquire_lock_checked(path: &Path, deadline: Instant, mut check_cancellation: impl FnMut() -> Result<()>) -> Result<File> {
    use std::os::unix::fs::OpenOptionsExt;
    let file = OpenOptions::new().read(true).write(true)
        .custom_flags(nix::libc::O_NOFOLLOW | nix::libc::O_CLOEXEC).open(path)
        .wrap_err("cannot open repository request lock")?;
    if !file.metadata()?.is_file() { bail!("repository request lock is not a regular file"); }
    loop {
        check_cancellation()?;
        if Instant::now() >= deadline { bail!("repository request lock deadline exceeded"); }
        #[allow(deprecated)]
        match flock(file.as_raw_fd(), FlockArg::LockExclusiveNonblock) {
            Ok(()) => {
                // Cancellation may have raced with successful flock. Do not
                // admit the request merely because ownership became available.
                check_cancellation()?;
                // Trusted JJ descendants retain the lease if the server dies.
                // Normal requests reap the whole group before dropping it.
                nix::fcntl::fcntl(file.as_raw_fd(), nix::fcntl::FcntlArg::F_SETFD(nix::fcntl::FdFlag::empty()))?;
                return Ok(file);
            },
            Err(nix::errno::Errno::EWOULDBLOCK) | Err(nix::errno::Errno::EINTR) =>
                thread::sleep(Duration::from_millis(10).min(deadline.saturating_duration_since(Instant::now()))),
            Err(error) => return Err(error).wrap_err("cannot acquire repository request lock"),
        }
    }
}

/// The caller gives every child its own session. No child may outlive ownership
/// of the request lock, even when the leader exits while descendants hold pipes.
fn run_bounded(command: &mut Command, deadline: Instant) -> Result<(i32, Vec<u8>, Vec<u8>)> {
    use bounded_process::{Deadline, Limits, OutputLimit, Ownership};
    let output = bounded_process::run(command, None, Limits {
        ownership: Ownership::Session,
        deadline: Deadline::Absolute(deadline),
        stdout: OutputLimit::Capture(MAX_OUTPUT),
        stderr: OutputLimit::Capture(MAX_OUTPUT),
        tick: Duration::from_millis(10),
    }, || Ok(()))?;
    let status = if output.timed_out { 124 } else { output.status.unwrap().code().unwrap_or(128) };
    Ok((status, output.stdout, output.stderr))
}

fn limits_and_cwd(fd: RawFd) -> impl FnMut() -> io::Result<()> {
    let parent = std::process::id();
    move || {
        let io_error = |error: nix::errno::Errno| io::Error::from_raw_os_error(error as i32);
        #[cfg(target_os = "linux")]
        {
            nix::sys::prctl::set_pdeathsig(Signal::SIGKILL).map_err(io_error)?;
            if nix::unistd::getppid().as_raw() != parent as i32 { return Err(io::Error::from_raw_os_error(nix::libc::ESRCH)); }
        }
        setsid().map_err(io_error)?;
        fchdir(fd).map_err(io_error)?;
        let limits = [
            (Resource::RLIMIT_CPU, 120), (Resource::RLIMIT_FSIZE, 64 << 20),
            (Resource::RLIMIT_NOFILE, 64),
        ];
        for (resource, value) in limits {
            setrlimit(resource, value, value).map_err(io_error)?;
        }
        Ok(())
    }
}

struct Runtime<'a> {
    source: &'a Path,
    work: Option<&'a Path>,
    mounts: &'a [workspaces::MountPoint],
    jj: &'a Path,
    config: &'a Path,
    config_home: &'a Path,
    push: Option<(&'a str, &'a push::Grant)>,
    #[cfg(test)]
    after_author_update: Option<&'a dyn Fn()>,
}

impl Runtime<'_> {
    fn trusted() -> Runtime<'static> {
        Runtime { source: Path::new(SOURCE_ROOT), work: Some(Path::new(WORK_ROOT)), mounts: &[], jj: Path::new("/trusted/bin/jj"), config: Path::new(TRUSTED_JJ_CONFIG), config_home: Path::new(CONFIG_HOME), push: None,
            #[cfg(test)]
            after_author_update: None,
        }
    }

    fn mutation_command(&self, identity: Option<(&str, &str)>, authority: &Workspace, linked_root: Option<&OwnedFd>) -> Command {
        // Native orchestration tests inject an untrusted-path JJ fixture; real
        // container tests exercise the production self-exec and Landlock path.
        #[cfg(test)]
        if self.source != Path::new(SOURCE_ROOT) { return self.command(identity); }
        let Some(root) = linked_root else { return self.command(identity); };
        let fd = root.as_raw_fd();
        let mut command = Command::new(TRUSTED_PROXY);
        command.arg("mutate-jj")
            .arg(serde_json::to_string(authority).expect("workspace authority serializes"))
            .arg(fd.to_string())
            .arg(serde_json::to_string(&identity).expect("identity serializes"));
        // Preserve only this pinned descriptor across the trusted self-exec.
        // fcntl is async-signal-safe; no policy construction runs after fork.
        unsafe { command.pre_exec(move || {
            nix::fcntl::fcntl(fd, nix::fcntl::FcntlArg::F_SETFD(nix::fcntl::FdFlag::empty()))
                .map_err(|error| io::Error::from_raw_os_error(error as i32))?;
            Ok(())
        }); }
        command
    }

    fn inspection_command(&self, identity: Option<(&str, &str)>) -> Command {
        // As with mutation_command, native orchestration tests use real JJ
        // directly; container tests cover self-exec and Landlock enforcement.
        #[cfg(test)]
        if self.source != Path::new(SOURCE_ROOT) {
            let mut command = self.command(identity);
            command.arg("--ignore-working-copy");
            return command;
        }
        let mut command = Command::new(TRUSTED_PROXY);
        command.arg("inspect-jj").arg(serde_json::to_string(&identity).expect("identity serializes"));
        command
    }

    fn command(&self, identity: Option<(&str, &str)>) -> Command {
        let mut command = Command::new(self.jj);
        command.args(["--no-pager", "--color=never", "--config-file"]).arg(self.config);
        if let Some((user, email)) = identity {
            command.arg("--config").arg(format!("user.name={user}"))
                .arg("--config").arg(format!("user.email={email}"));
        }
        command
    }
}

#[cfg(test)]
fn execute(
    request: &Request,
    command_policy: &policy::Policy,
    root: RawFd,
    workspaces: &[Workspace],
    temporary_directory: &str,
    peer: Option<&UnixStream>,
) -> Response {
    execute_with_runtime(request, command_policy, root, workspaces, temporary_directory, &Runtime::trusted(), Instant::now() + TIMEOUT, peer)
}

fn execute_with_runtime(
    request: &Request, command_policy: &policy::Policy, root: RawFd,
    workspaces: &[Workspace], temporary_directory: &str, runtime: &Runtime<'_>, deadline: Instant, peer: Option<&UnixStream>,
) -> Response {
    let failure = |message: String| Response { version: PROTOCOL_VERSION, exit: 2, stdout: String::new(), stderr: format!("jj proxy: {message}\n") };
    if request.version != PROTOCOL_VERSION { return failure("unsupported protocol version".into()); }
    let valid_identity = |value: &str, limit: usize| {
        !value.is_empty() && value.len() <= limit && !value.chars().any(char::is_control)
    };
    let identity = match (&request.user, &request.email) {
        (Some(user), Some(email))
            if valid_identity(user, 128) && valid_identity(email, 254) =>
        {
            Some((user.as_str(), email.as_str()))
        }
        (None, None) => None,
        _ => return failure("invalid agent identity".into()),
    };
    if matches!(request.mode, RequestMode::Inspect) && request.agent_split.is_some() {
        return failure("agent split is not allowed in inspection mode".into());
    }
    let (repository_selector, argv) = if request.agent_split.is_some() {
        (None, Vec::new())
    } else {
        match policy::extract_repository(&request.argv) {
            Ok(parsed) => parsed,
            Err(error) => return failure(error.to_string()),
        }
    };
    if let Some(split) = &request.agent_split {
        if !request.argv.is_empty() {
            return failure("agent split cannot include Jujutsu arguments".into());
        }
        if split.patch.is_empty() || split.patch.len() > MAX_REQUEST / 2
            || split.message.is_empty() || split.message.len() > 4096
            || split.revision.is_empty() || split.revision.len() > 4096
            || split.message.contains('\0') || split.revision.contains('\0')
        {
            return failure("invalid agent split request".into());
        }
    }
    let open_path = |path: &str| -> Result<OwnedFd> {
        if Path::new(path).starts_with(runtime.source) { return open_cwd(root, path, runtime.source); }
        let work = runtime.work.ok_or_else(|| eyre!("cwd is outside the mounted workspace roots"))?;
        let fd = File::open(work).wrap_err("cannot open work root")?;
        open_cwd(fd.as_raw_fd(), path, work)
    };
    let cwd = match open_path(&request.cwd) { Ok(fd) => fd, Err(error) => return failure(error.to_string()) };
    if request.argv.as_slice() == [":ready"] && request.agent_split.is_none() {
        return Response { version: PROTOCOL_VERSION, exit: 0, stdout: String::new(), stderr: String::new() };
    }
    let (workspace, authority) = match select_repository(request, workspaces, runtime.source, runtime.work, repository_selector.as_deref()) {
        Ok(selection) => selection,
        Err(error) => return failure(error.to_string()),
    };
    let configure_jj_command = |mut command: Command, inspect| {
        if repository_selector.is_some() || request.agent_split.is_some() {
            command.arg("--repository").arg(&workspace);
        }
        command.env_clear().envs(command_environment(identity, temporary_directory))
            .env("XDG_CONFIG_HOME", runtime.config_home)
            .stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped());
        if inspect {
            for key in ["JJ_PROXY_REPO", "JJ_PROXY_WORKSPACES"] {
                if let Ok(value) = env::var(key) { command.env(key, value); }
            }
        }
        // SAFETY: limits_and_cwd uses only async-signal-safe syscalls; cwd
        // outlives each spawn and no proxy reader threads exist at fork.
        unsafe { command.pre_exec(limits_and_cwd(cwd.as_raw_fd())); }
        command
    };
    if let [git, push, rest @ ..] = argv.as_slice() {
        let help_only = matches!(rest, [flag] if matches!(flag.as_str(), "-h" | "--help"));
        if git == "git" && push == "push" && !help_only {
            let Some((active, grant)) = runtime.push else { return failure("push is not enabled for this session".into()); };
            let Some(authority) = authority.filter(|entry| {
                entry.root == active && workspace == Path::new(active)
            }) else { return failure("push is only allowed from the active checkout in mutation mode".into()); };
            if repository_selector.is_some() {
                return failure("repository selectors are not allowed for push".into());
            }
            // A linked workspace may share a store and lock but cannot use the
            // push authority, even when it was the startup working directory.
            if !fs::symlink_metadata(workspace.join(".jj/repo")).is_ok_and(|entry| entry.is_dir()) {
                return failure("push is not allowed from a linked workspace".into());
            }
            let context = match grant.prepare(rest, authority) {
                Ok(context) => context, Err(error) => return failure(error.to_string()),
            };
            let _lock = match acquire_lock_checked(Path::new(&authority.lock), deadline, || check_peer(peer)) {
                Ok(lock) => lock, Err(error) => return failure(error.to_string()),
            };
            let mut command = configure_jj_command(runtime.command(identity), false);
            command.arg("--repository").arg(workspace);
            if let Err(error) = context.configure(&mut command, Path::new(TRUSTED_PROXY)) {
                return failure(error.to_string());
            }
            if let Err(error) = check_peer(peer) { return failure(error.to_string()); }
            return match run_bounded(&mut command, deadline) {
                Ok((status, stdout, stderr)) if stdout.len() <= MAX_OUTPUT && stderr.len() <= MAX_OUTPUT =>
                    Response { version: PROTOCOL_VERSION, exit: status, stdout: String::from_utf8_lossy(&stdout).into_owned(), stderr: String::from_utf8_lossy(&stderr).into_owned() },
                Ok(_) => failure("output limit exceeded".into()),
                Err(error) => failure(format!("could not execute jj git push: {error}")),
            };
        }
    }
    let linked_authority = authority.filter(|entry| Path::new(&entry.root) != workspace);
    let access = match authority {
        None => policy::Access::Inspect,
        Some(_) if linked_authority.is_some()
            && runtime.work.is_some_and(|root| workspace != root && workspace.starts_with(root)) =>
        {
            policy::Access::LinkedWorkspace
        }
        Some(_) => policy::Access::Mutate,
    };
    let mut inspection_prepared = false;
    let prepare_inspection = || prepare_inspection_config_deadline(&workspace, runtime.jj,
        runtime.config, runtime.config_home, deadline).wrap_err("cannot prepare inspection repository config");
    let decision = if request.agent_split.is_none() {
        let validation = command_policy.validate_with_help(&argv, access, |path| {
            prepare_inspection()?;
            inspection_prepared = true;
            // Ask JJ whether these are subcommands, without running them.
            let mut check = configure_jj_command(runtime.inspection_command(identity), true);
            check.arg("help").args(path);
            let (status, _, stderr) = run_bounded(&mut check, deadline).wrap_err("could not check jj help path")?;
            match status {
                0 => Ok(true),
                // A parser rejection grants no new permission. Preserve the
                // ordinary policy for invocations that already matched it.
                2 => Ok(false),
                124 => Err(io::Error::new(io::ErrorKind::TimedOut, "jj help check deadline exceeded").into()),
                _ => {
                    bail!("could not check jj help path: jj exited with {status}: {}",
                        String::from_utf8_lossy(&stderr[..stderr.len().min(8192)]).trim());
                }
            }
        });
        match validation {
            Ok(decision) => Some(decision),
            Err(error) if error.downcast_ref::<io::Error>().is_some_and(|error| error.kind() == io::ErrorKind::TimedOut) => {
                return Response { version: PROTOCOL_VERSION, exit: 124, stdout: String::new(), stderr: format!("jj proxy: {error:#}\n") };
            }
            Err(error) => return failure(error.to_string()),
        }
    } else { None };
    // A selector can only reduce authority. Use the same read-only child and
    // skip mutation locks and hooks even when the repository permits writes.
    let inspect = authority.is_none() || decision.as_ref().is_some_and(|decision| decision.read_only);
    let authority = authority.filter(|_| !inspect);
    let linked_root = if let Some(authority) = linked_authority.filter(|_| !inspect) {
        let fd = match open_path(workspace.to_str().unwrap()) {
            Ok(fd) => fd, Err(error) => return failure(error.to_string()),
        };
        if let Err(error) = workspaces::validate_linked_scope(&fd, authority, workspaces, runtime.mounts) {
            return failure(error.to_string());
        }
        Some(fd)
    } else { None };
    let argv = decision.as_ref().map_or(argv, |decision| decision.argv.clone());
    let updates_author = request.agent_split.as_ref().is_some_and(|split| split.revision == "@")
        || decision.is_some_and(|decision| decision.updates_author);
    if inspect {
        if request.agent_split.is_some() { return failure("agent split is not allowed in inspection mode".into()); }
        if !inspection_prepared {
            if let Err(error) = prepare_inspection() { return failure(format!("{error:#}")); }
        }
    }

    // An owned descriptor covers every mutating action, including commands
    // without an author hook. Never acquire a second repository lock.
    let _request_lock = if let Some(authority) = authority {
        match acquire_lock_checked(Path::new(&authority.lock), deadline, || check_peer(peer)) {
            Ok(lock) => Some(lock), Err(error) => return failure(error.to_string()),
        }
    } else { None };
    if !inspect {
        if let Err(error) = check_peer(peer) { return failure(error.to_string()); }
    }
    if let Some(split) = &request.agent_split {
        if let Err(error) = fs::write(runtime.config_home.join("agent-split.patch"), &split.patch) {
            return failure(format!("could not stage split patch: {error}"));
        }
    }
    if !inspect && updates_author {
        if let Err(error) = check_peer(peer) { return failure(error.to_string()); }
        let mut update = runtime.mutation_command(identity, authority.unwrap(), linked_root.as_ref());
        update.args(["metaedit", "--update-author", "-r", "@", "--quiet"]);
        update.arg("--repository").arg(&workspace);
        update.env_clear().envs(command_environment(identity, temporary_directory))
            .env("XDG_CONFIG_HOME", runtime.config_home)
            .stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
        // JJ preserves the existing author on commit. Update it to match the
        // requested identity or trusted default, even if @ had a different author.
        unsafe { update.pre_exec(limits_and_cwd(cwd.as_raw_fd())); }
        if let Err(error) = check_peer(peer) { return failure(error.to_string()); }
        match run_bounded(&mut update, deadline) {
            Ok((124, _, _)) => return Response { version: PROTOCOL_VERSION, exit: 124, stdout: String::new(), stderr: "jj proxy: author update deadline exceeded\n".into() },
            Err(error) if Instant::now() >= deadline => return failure(format!("author update deadline exceeded: {error}")),
            _ => {}
        }
        #[cfg(test)]
        if let Some(callback) = runtime.after_author_update { callback(); }
    }

    let command = if inspect {
        runtime.inspection_command(identity)
    } else {
        runtime.mutation_command(identity, authority.unwrap(), linked_root.as_ref())
    };
    let mut command = configure_jj_command(command, inspect);
    if let Some(split) = &request.agent_split {
        command.args([
            "split", "--tool", "agent-split", &format!("--message={}", split.message),
            "-r", split.revision.as_str(),
        ]);
    } else {
        command.args(&argv);
    }
    if !inspect && !updates_author {
        if let Err(error) = check_peer(peer) { return failure(error.to_string()); }
    }
    let output = match run_bounded(&mut command, deadline) {
        Ok(output) => output,
        Err(error) => return failure(format!("could not execute jj: {error}")),
    };
    let (status, stdout, stderr) = output;
    if stdout.len() > MAX_OUTPUT || stderr.len() > MAX_OUTPUT {
        return failure("output limit exceeded".into());
    }
    if status == 0 && !inspect && updates_author {
        let mut reset = runtime.mutation_command(None, authority.unwrap(), linked_root.as_ref());
        reset.args(["metaedit", "--update-author", "-r", "@", "--quiet"]);
        reset.arg("--repository").arg(&workspace);
        reset.env_clear().envs(trusted_environment(temporary_directory))
            .env("XDG_CONFIG_HOME", runtime.config_home)
            .stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
        // A successful agent command may create or snapshot a new working-copy
        // commit. Return its author to the repository identity so later human
        // work is not attributed to the agent that happened to create `@`.
        unsafe { reset.pre_exec(limits_and_cwd(cwd.as_raw_fd())); }
        match run_bounded(&mut reset, deadline) {
            Ok((124, _, _)) => return Response { version: PROTOCOL_VERSION, exit: 124, stdout: String::from_utf8_lossy(&stdout).into_owned(), stderr: "jj proxy: author reset deadline exceeded\n".into() },
            Err(error) if Instant::now() >= deadline => return failure(format!("author reset deadline exceeded: {error}")),
            _ => {}
        }
    }
    Response { version: PROTOCOL_VERSION, exit: status, stdout: String::from_utf8_lossy(&stdout).into_owned(), stderr: String::from_utf8_lossy(&stderr).into_owned() }
}

fn startup_timeout(value: Option<&str>) -> Result<Duration> {
    let Some(value) = value else { return Ok(TIMEOUT); };
    if value.is_empty() || !value.bytes().all(|byte| byte.is_ascii_digit()) {
        bail!("JJ_PROXY_STARTUP_TIMEOUT_SECS must be a positive integer");
    }
    let seconds: u64 = value.parse().wrap_err("invalid JJ_PROXY_STARTUP_TIMEOUT_SECS")?;
    if seconds == 0 { bail!("JJ_PROXY_STARTUP_TIMEOUT_SECS must be a positive integer"); }
    Ok(Duration::from_secs(seconds))
}

fn serve() -> Result<()> {
    let command_policy = policy::Policy::parse(&env::var("JJ_PROXY_POLICY_TOML")
        .wrap_err("JJ_PROXY_POLICY_TOML must be set by the launcher")?)
        .wrap_err("invalid JJ_PROXY_POLICY_TOML")?;
    let push = match env::var("JJ_PROXY_PUSH") {
        Ok(value) => {
            let grant = push::Grant::parse(&value)?;
            grant.verify_namespace()?;
            Some(grant)
        }
        Err(env::VarError::NotPresent) => None,
        Err(error) => return Err(error).wrap_err("invalid JJ_PROXY_PUSH"),
    };
    let active = env::var("JJ_PROXY_REPO").wrap_err("active workspace is not configured")?;
    // The server retains its mutation policy; inspection children add a
    // read-only policy before executing Jujutsu.
    let workspaces = workspaces::load()?;
    let mounts = workspaces::mount_points()?;
    let mut runtime = Runtime::trusted();
    runtime.mounts = &mounts;
    runtime.push = push.as_ref().map(|grant| (active.as_str(), grant));
    let source_root = File::open(SOURCE_ROOT).wrap_err("cannot open source")?;
    fs::create_dir_all(CONFIG_HOME).wrap_err("cannot create secure config directory")?;
    fs::set_permissions(CONFIG_HOME, fs::Permissions::from_mode(0o700)).wrap_err("cannot secure config directory")?;
    fs::create_dir_all(TEMP_HOME).wrap_err("cannot create Jujutsu temporary directory")?;
    fs::set_permissions(TEMP_HOME, fs::Permissions::from_mode(0o700))
        .wrap_err("cannot secure Jujutsu temporary directory")?;
    execution_policy::install_workspaces(&workspaces, true)?;
    let startup_budget = match env::var("JJ_PROXY_STARTUP_TIMEOUT_SECS") {
        Ok(value) => startup_timeout(Some(&value))?,
        Err(env::VarError::NotPresent) => startup_timeout(None)?,
        Err(error) => return Err(error).wrap_err("invalid JJ_PROXY_STARTUP_TIMEOUT_SECS"),
    };
    // One startup budget covers all stores, not one full timeout per root.
    let deadline = Instant::now().checked_add(startup_budget).ok_or_else(|| eyre!("startup deadline is out of range"))?;
    for workspace in &workspaces {
        let _lock = acquire_lock(Path::new(&workspace.lock), deadline)?;
        prepare_jj_config_deadline(&workspace.root, "--repo", Path::new("/trusted/bin/jj"), Path::new(TRUSTED_JJ_CONFIG), Path::new(CONFIG_HOME), deadline)?;
        prepare_jj_config_deadline(&workspace.root, "--workspace", Path::new("/trusted/bin/jj"), Path::new(TRUSTED_JJ_CONFIG), Path::new(CONFIG_HOME), deadline)?;
    }
    let socket = socket_path();
    let _ = fs::remove_file(&socket);
    let listener = UnixListener::bind(&socket).wrap_err("cannot bind proxy socket")?;
    fs::set_permissions(&socket, fs::Permissions::from_mode(0o666)).wrap_err("cannot set proxy socket permissions")?;
    for connection in listener.incoming() {
        let mut stream = match connection { Ok(stream) => stream, Err(error) => { eprintln!("jj proxy: accept: {error}"); continue; } };
        let _ = stream.set_read_timeout(Some(Duration::from_secs(5)));
        let response = match read_frame(&mut stream, MAX_REQUEST)
            .and_then(|bytes| { require_eof(&mut stream)?; Ok(bytes) })
            .and_then(|bytes| serde_json::from_slice::<Request>(&bytes).map_err(|e| io::Error::new(io::ErrorKind::InvalidData, e))) {
            Ok(request) => execute_with_runtime(
                &request, &command_policy, source_root.as_raw_fd(), &workspaces,
                TEMP_HOME, &runtime, Instant::now() + TIMEOUT, Some(&stream),
            ),
            Err(error) => Response { version: PROTOCOL_VERSION, exit: 2, stdout: String::new(), stderr: format!("jj proxy: invalid request: {error}\n") },
        };
        if let Ok(body) = serde_json::to_vec(&response) { let _ = write_frame(&mut stream, &body); }
    }
    Ok(())
}

fn client(args: Vec<String>) -> Result<i32> {
    let cwd = fs::canonicalize(env::current_dir().wrap_err("cannot read current directory")?).wrap_err("cannot resolve current directory")?;
    if !cwd.starts_with(SOURCE_ROOT) && !cwd.starts_with(WORK_ROOT) { bail!("current directory is outside the mounted workspace roots"); }
    let inspect = env::var_os("JJ_PROXY_INSPECT").is_some();
    let cwd = cwd.to_str().ok_or_else(|| eyre!("non-UTF-8 current directory"))?.to_owned();
    let request = Request {
        version: PROTOCOL_VERSION,
        mode: if inspect { RequestMode::Inspect } else { RequestMode::Mutate },
        cwd,
        argv: args,
        agent_split: None,
        user: env::var("JJ_USER").ok(),
        email: env::var("JJ_EMAIL").ok(),
    };
    let body = serde_json::to_vec(&request).wrap_err("cannot encode request")?;
    let proxy_dir = env::var("SANDBOX_PROXY_DIR").wrap_err("sandbox proxy directory is not configured")?;
    let configured_socket = socket_path();
    let socket = if Path::new(&configured_socket).exists() {
        configured_socket
    } else {
        format!("{proxy_dir}/jj/socket")
    };
    let mut stream = UnixStream::connect(socket).wrap_err("proxy unavailable")?;
    stream.set_read_timeout(Some(TIMEOUT + Duration::from_secs(5))).wrap_err("cannot configure proxy socket")?;
    stream.set_write_timeout(Some(Duration::from_secs(5))).wrap_err("cannot configure proxy socket")?;
    write_frame(&mut stream, &body).wrap_err("cannot send proxy request")?;
    stream.shutdown(Shutdown::Write).wrap_err("cannot finish proxy request")?;
    let response: Response = serde_json::from_slice(&read_frame(&mut stream, MAX_OUTPUT * 3).wrap_err("cannot read proxy response")?).wrap_err("cannot decode proxy response")?;
    if response.version != PROTOCOL_VERSION { bail!("unsupported response version"); }
    print!("{}", response.stdout); eprint!("{}", response.stderr);
    Ok(response.exit)
}

fn forward() -> Result<i32> {
    let configured_socket = socket_path();
    let socket = if Path::new(&configured_socket).exists() {
        configured_socket
    } else {
        DEFAULT_SOCKET.to_owned()
    };
    let mut stream = UnixStream::connect(socket).wrap_err("proxy unavailable")?;
    let stdin = io::stdin();
    let mut input = stdin.lock();
    io::copy(&mut input, &mut stream).wrap_err("cannot forward proxy request")?;
    stream.shutdown(Shutdown::Write).wrap_err("cannot finish proxy request")?;
    let stdout = io::stdout();
    let mut output = stdout.lock();
    io::copy(&mut stream, &mut output).wrap_err("cannot forward proxy response")?;
    Ok(0)
}

fn inspect_jj(args: &[String]) -> Result<i32> {
    if args.len() < 2 {
        bail!("invalid inspection invocation");
    }
    let identity: Option<(String, String)> = serde_json::from_str(&args[0])?;
    let workspaces = workspaces::load()?;
    execution_policy::install_workspaces(&workspaces, false)?;
    let mut command = Runtime::trusted().command(identity.as_ref().map(|(user, email)| (user.as_str(), email.as_str())));
    command.arg("--ignore-working-copy").args(&args[1..]);
    Err(command.exec().into())
}

fn mutate_jj(args: &[String]) -> Result<i32> {
    if args.len() < 3 { bail!("invalid scoped mutation invocation"); }
    let authority: Workspace = serde_json::from_str(&args[0])?;
    let fd: RawFd = args[1].parse()?;
    nix::fcntl::fcntl(fd, nix::fcntl::FcntlArg::F_GETFD).wrap_err("invalid workspace descriptor")?;
    // SAFETY: the trusted server transfers this open descriptor across self-exec.
    let root = unsafe { OwnedFd::from_raw_fd(fd) };
    let identity: Option<(String, String)> = serde_json::from_str(&args[2])?;
    execution_policy::install_linked_workspace_with_paths(&authority, &root, &execution_policy::PolicyPaths {
        source: Path::new(SOURCE_ROOT), work: Some(Path::new(WORK_ROOT)), trusted: Path::new("/trusted"), trusted_bin: Path::new("/trusted/bin"),
        config: Path::new(CONFIG_HOME), socket: Path::new("/run/sandbox-proxy"),
        secrets: Path::new("/run/secrets"),
    })?;
    // Do not leak the workspace capability to JJ or its helpers.
    drop(root);
    let mut command = Runtime::trusted().command(identity.as_ref().map(|(user, email)| (user.as_str(), email.as_str())));
    command.args(&args[3..]);
    Err(command.exec().into())
}

fn github_credential_matches(input: &str, expected_path: Option<&str>) -> Result<bool> {
    let mut protocol = None;
    let mut host = None;
    let mut path = None;
    for line in input.lines().take_while(|line| !line.is_empty()) {
        let (key, value) = line.split_once('=').ok_or_else(|| eyre!("invalid Git credential request"))?;
        match key {
            "protocol" => protocol = Some(value),
            "host" => host = Some(value),
            "path" => path = Some(value),
            _ => {}
        }
    }
    Ok(protocol == Some("https") && host == Some("github.com")
        && expected_path.is_none_or(|expected| path == Some(expected)))
}

fn github_credential_response(token: &str) -> Result<String> {
    if token.is_empty() || token.bytes().any(|byte| matches!(byte, 0 | b'\n' | b'\r')) {
        bail!("invalid GitHub credential");
    }
    Ok(format!("username=x-access-token\npassword={token}\n"))
}

fn github_credential(args: &[String], expected_path: Option<&str>) -> Result<i32> {
    if args != ["get"] {
        return Ok(0);
    }
    let mut input = String::new();
    io::stdin().take(4097).read_to_string(&mut input)
        .wrap_err("cannot read Git credential request")?;
    if input.len() > 4096 {
        bail!("Git credential request is too large");
    }
    if github_credential_matches(&input, expected_path)? {
        let token_path = if expected_path.is_some() { push::TOKEN } else { GITHUB_TOKEN };
        let token = fs::read_to_string(token_path).wrap_err("cannot read staged GitHub credential")?;
        print!("{}", github_credential_response(&token)?);
    }
    Ok(0)
}

fn main() {
    color_eyre::install().expect("could not install error reporter");
    let executable = env::args().next().unwrap_or_default();
    let mut args: Vec<String> = env::args().skip(1).collect();
    if args.first().map(String::as_str) == Some("reject-editor") {
        eprintln!("jj proxy: interactive editors are disabled; pass a message with -m");
        std::process::exit(1);
    }
    let result = if executable == TRUSTED_PROXY && env::var_os(push::GIT_CONTEXT).is_some() {
        env::var(push::GIT_CONTEXT).wrap_err("invalid Git push environment")
            .and_then(|context| push::git_subprocess(&context, &args, Path::new(TEMP_HOME)))
    } else if executable == TRUSTED_PROXY && args.first().map(String::as_str) == Some("github-push-credential") {
        env::var(push::CREDENTIAL_PATH).wrap_err("missing approved GitHub push repository")
            .and_then(|path| github_credential(&args[1..], Some(&path)))
    } else if executable.ends_with("sandbox-proxy-forward") {
        forward()
    } else if args.first().map(String::as_str) == Some("serve") {
        serve().map(|_| 0)
    } else if args.first().map(String::as_str) == Some("inspect-jj") {
        inspect_jj(&args[1..])
    } else if args.first().map(String::as_str) == Some("mutate-jj") {
        mutate_jj(&args[1..])
    } else if executable.ends_with("github-credential") {
        github_credential(&args, None)
    } else if args.first().map(String::as_str) == Some("github-credential") {
        github_credential(&args[1..], None)
    } else {
        client(std::mem::take(&mut args))
    };
    match result { Ok(code) => std::process::exit(code), Err(error) => { eprintln!("jj proxy: {error:?}"); std::process::exit(125); } }
}

#[cfg(test)]
mod tests {
    use super::*;

    use std::path::PathBuf;

    #[test]
    fn accepts_frame_followed_by_eof() {
        let (mut sender, mut receiver) = UnixStream::pair().unwrap();
        write_frame(&mut sender, b"request").unwrap();
        sender.shutdown(Shutdown::Write).unwrap();
        assert_eq!(b"request", read_frame(&mut receiver, 32).unwrap().as_slice());
        require_eof(&mut receiver).unwrap();
    }

    #[test]
    fn rejects_trailing_request_bytes() {
        let (mut sender, mut receiver) = UnixStream::pair().unwrap();
        write_frame(&mut sender, b"request").unwrap();
        sender.write_all(b"trailing").unwrap();
        sender.shutdown(Shutdown::Write).unwrap();
        read_frame(&mut receiver, 32).unwrap();
        assert_eq!(io::ErrorKind::InvalidData, require_eof(&mut receiver).unwrap_err().kind());
    }

    #[test]
    fn jj_command_discovers_the_workspace_and_applies_trusted_config_at_cli_precedence() {
        let command = jj_command();
        let args: Vec<_> = command.get_args().collect();
        assert!(!args.iter().any(|arg| *arg == "--repository"));
        assert!(args.windows(2).any(|args| {
            args[0] == "--config-file" && args[1] == TRUSTED_JJ_CONFIG
        }));
    }

    #[test]
    fn agent_command_overrides_the_trusted_human_identity() {
        let command = agent_jj_command("Pi gpt-test", "pi@example.test");
        let args: Vec<_> = command.get_args().collect();
        assert!(args.windows(2).any(|args| {
            args[0] == "--config" && args[1] == "user.name=Pi gpt-test"
        }));
        assert!(args.windows(2).any(|args| {
            args[0] == "--config" && args[1] == "user.email=pi@example.test"
        }));
    }

    #[test]
    fn inspection_prepares_config_without_changing_repository_metadata() {
        let jj = env::var_os("JJ_PROXY_TEST_JJ").or_else(|| env::var_os("DOTFILES_TEST_JJ_REAL")).map(PathBuf::from).or_else(|| {
            ["/trusted/bin/jj", "/opt/agent-tools/bin/jj", "/opt/homebrew/bin/jj"]
                .into_iter().map(PathBuf::from).find(|path| {
                    fs::symlink_metadata(path).is_ok_and(|metadata| metadata.file_type().is_file())
                })
        });
        let Some(jj) = jj else {
            eprintln!("skipping inspection config test: set JJ_PROXY_TEST_JJ to a real jj binary");
            return;
        };
        let child_root = env::var_os("JJ_PROXY_INSPECTION_TEST_ROOT");
        if child_root.is_none() {
            let root = env::temp_dir().join(format!("jj-proxy-inspect-config-{}", std::process::id()));
            fs::create_dir(&root).unwrap();
            let root = fs::canonicalize(root).unwrap();
            // Configuration helpers also spawn JJ. Isolate the whole case
            // without changing the working directory of parallel tests.
            let output = Command::new(env::current_exe().unwrap())
                .args(["--exact", "tests::inspection_prepares_config_without_changing_repository_metadata", "--nocapture"])
                .current_dir(&root)
                .env("JJ_PROXY_INSPECTION_TEST_ROOT", &root)
                .env("JJ_PROXY_TEST_JJ", &jj)
                .output().unwrap();
            assert!(output.status.success(), "inspection child failed:\n{}\n{}",
                String::from_utf8_lossy(&output.stdout), String::from_utf8_lossy(&output.stderr));
            assert!(root.join("linked/.jj/repo").is_file(), "inspection child did not run the linked-workspace case");
            fs::remove_dir_all(root).unwrap();
            return;
        }
        let root = PathBuf::from(child_root.unwrap());
        assert_eq!(root, env::current_dir().unwrap());
        let repo = root.join("repo");
        let original_home = root.join("original-config");
        let inspection_home = root.join("inspection-config");
        let trusted_config = root.join("trusted.toml");
        fs::write(&trusted_config, include_str!("../jj.toml")).unwrap();
        let output = Command::new(&jj).args(["git", "init"]).arg(&repo)
            .env_clear().env("HOME", "/nonexistent").env("XDG_CONFIG_HOME", &original_home)
            .output().unwrap();
        assert!(output.status.success(), "{}", String::from_utf8_lossy(&output.stderr));
        prepare_jj_config(repo.to_str().unwrap(), "--repo", &jj, &trusted_config, &original_home).unwrap();
        let config_id = repo.join(".jj/repo/config-id");
        let before = fs::read(&config_id).unwrap();
        fs::set_permissions(config_id.parent().unwrap(), fs::Permissions::from_mode(0o500)).unwrap();
        prepare_inspection_config(&repo, &jj, &trusted_config, &inspection_home).unwrap();
        assert_eq!(before, fs::read(&config_id).unwrap());
        let metadata = inspection_home.join("jj/repos").join(String::from_utf8(before).unwrap()).join("metadata.binpb");
        assert!(!fs::read(metadata).unwrap().is_empty());
        fs::set_permissions(&inspection_home, fs::Permissions::from_mode(0o500)).unwrap();
        let output = Command::new(&jj).args(["--config-file"]).arg(&trusted_config)
            .args(["--repository"]).arg(&repo).args(["--ignore-working-copy", "status"])
            .env_clear().env("HOME", "/nonexistent").env("XDG_CONFIG_HOME", &inspection_home)
            .output().unwrap();
        assert!(output.status.success(), "{}", String::from_utf8_lossy(&output.stderr));
        fs::set_permissions(&inspection_home, fs::Permissions::from_mode(0o700)).unwrap();
        fs::set_permissions(config_id.parent().unwrap(), fs::Permissions::from_mode(0o700)).unwrap();
        let linked = root.join("linked");
        let output = Command::new(&jj).args(["--repository"]).arg(&repo)
            .args(["workspace", "add"]).arg(&linked)
            .env_clear().env("HOME", "/nonexistent").env("XDG_CONFIG_HOME", &original_home)
            .output().unwrap();
        assert!(output.status.success(), "{}", String::from_utf8_lossy(&output.stderr));
        assert!(linked.join(".jj/repo").is_file());
        let linked_home = root.join("linked-config");
        fs::set_permissions(config_id.parent().unwrap(), fs::Permissions::from_mode(0o500)).unwrap();
        prepare_inspection_config(&linked, &jj, &trusted_config, &linked_home).unwrap();
        let output = Command::new(&jj).args(["--config-file"]).arg(&trusted_config)
            .args(["--repository"]).arg(&linked).args(["--ignore-working-copy", "status"])
            .env_clear().env("HOME", "/nonexistent").env("XDG_CONFIG_HOME", &linked_home)
            .output().unwrap();
        assert!(output.status.success(), "{}", String::from_utf8_lossy(&output.stderr));
        fs::set_permissions(config_id.parent().unwrap(), fs::Permissions::from_mode(0o700)).unwrap();
    }

    #[test]
    fn repository_selector_grants_writes_only_to_the_selected_workspace() {
        let root = env::temp_dir().join(format!("jj-proxy-selector-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let source = root.join("src");
        let selected = source.join("selected");
        let other = source.join("other");
        let outside = root.join("outside");
        for path in [&selected, &other, &outside] { fs::create_dir_all(path.join(".jj/repo")).unwrap(); }
        let source = fs::canonicalize(source).unwrap();
        let selected = source.join("selected");
        let other = source.join("other");
        fs::create_dir_all(selected.join("nested")).unwrap();
        std::os::unix::fs::symlink(&outside, selected.join("nested/escape")).unwrap();
        let mut request = Request {
            version: PROTOCOL_VERSION, mode: RequestMode::Mutate, cwd: selected.join("nested").to_str().unwrap().into(),
            argv: vec!["status".into()], agent_split: None, user: None, email: None,
        };
        let select = |request: &Request, authority: &[Workspace], source: &Path, selector: Option<&str>| {
            select_repository(request, authority, source, None, selector).map(|(root, authority)| (root, authority.is_none()))
        };
        let authority = vec![test_authority(&source, "selected")];
        assert_eq!((selected.clone(), false), select(&request, &authority, &source, Some(".")).unwrap());
        assert_eq!((other.clone(), true), select(&request, &authority, &source, Some("../../other")).unwrap());
        assert!(select(&request, &authority, &source, Some(outside.to_str().unwrap())).is_err());
        assert!(select(&request, &authority, &source, Some("escape")).is_err());
        let mut both = authority.clone();
        both.push(test_authority(&source, "other"));
        assert_eq!((other.clone(), false), select(&request, &both, &source, Some("../../other")).unwrap());
        request.mode = RequestMode::Inspect;
        assert_eq!((other.clone(), true), select(&request, &both, &source, Some("../../other")).unwrap());
        request.cwd = other.to_string_lossy().into_owned();
        assert_eq!((selected, true), select(&request, &authority, &source, Some("../selected")).unwrap());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn trusted_config_preserves_the_effective_security_settings() {
        let config = include_str!("../jj.toml");
        for setting in [
            r#"editor = ["/trusted/bin/jj-proxy", "reject-editor"]"#,
            r#"diff-editor = ":builtin""#,
            r#"merge-editor = ":builtin""#,
            r#"diff-formatter = ":git""#,
            r#"behavior = "drop""#,
        ] {
            assert!(
                config.lines().any(|line| line == setting),
                "trusted config is missing {setting:?}",
            );
        }
    }

    #[test]
    fn jj_uses_the_private_proxy_volume_for_temporary_files() {
        let environment: std::collections::HashMap<_, _> =
            command_environment(Some(("agent", "agent@example.test")), TEMP_HOME)
                .into_iter()
                .collect();
        assert_eq!(Some(&TEMP_HOME), environment.get("TMPDIR"));
        assert!(!environment.contains_key("JJ_CONFIG"));
        assert_eq!(Some(&"agent"), environment.get("JJ_USER"));
        assert_eq!(Some(&"2"), environment.get("GIT_CONFIG_COUNT"));
        assert_eq!(
            Some(&"credential.https://github.com.helper"),
            environment.get("GIT_CONFIG_KEY_1"),
        );
        assert_eq!(
            Some(&"/trusted/bin/github-credential"),
            environment.get("GIT_CONFIG_VALUE_1"),
        );

        let trusted: std::collections::HashMap<_, _> =
            trusted_environment(TEMP_HOME).into_iter().collect();
        assert!(!trusted.contains_key("JJ_USER"));
        assert!(!trusted.contains_key("JJ_EMAIL"));
    }

    #[test]
    fn github_credential_helper_answers_only_github_https_requests() {
        let token = "github_pat_owned_test_token";
        assert!(github_credential_matches("protocol=https\nhost=github.com\n\n", None).unwrap());
        assert!(!github_credential_matches("protocol=https\nhost=example.com\n\n", None).unwrap());
        assert_eq!(format!("username=x-access-token\npassword={token}\n"), github_credential_response(token).unwrap());
        assert!(github_credential_response("token\nsecond-line").is_err());

        let path = Some("example/repository.git");
        assert!(github_credential_matches("protocol=https\nhost=github.com\npath=example/repository.git\n\n", path).unwrap());
        for input in ["protocol=https\nhost=github.com\n\n", "protocol=https\nhost=github.com\npath=example/other.git\n\n",
            "protocol=https\nhost=github.com:443\npath=example/repository.git\n\n"] {
            assert!(!github_credential_matches(input, path).unwrap());
        }
    }

    #[test]
    fn push_request_authority_does_not_follow_repository_selectors_or_shared_stores() {
        let root = env::temp_dir().join(format!("jj-push-authority-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        let active = test_authority(&root, "active");
        let secondary = test_authority(&root, "secondary");
        for workspace in [&active, &secondary] {
            fs::create_dir_all(&workspace.jj_repo).unwrap();
            fs::write(&workspace.lock, "").unwrap();
        }
        let child = root.join("active/linked");
        fs::create_dir_all(child.join(".jj")).unwrap();
        fs::write(child.join(".jj/repo"), &active.jj_repo).unwrap();
        let linked = Workspace { root: child.to_str().unwrap().into(), ..active.clone() };
        let source = File::open(&root).unwrap();
        let workspaces = [active.clone(), secondary.clone(), linked.clone()];
        let policy = policy::Policy::parse(include_str!("../policy.toml")).unwrap();
        let grant = push::Grant::parse(r#"{"remote":"origin","url":"https://github.com/acme/demo.git","branch_prefix":"dev/"}"#).unwrap();
        let admission = |startup: Option<&str>, here: &str, inspect, select| {
            let runtime = Runtime {
                source: &root, work: None, mounts: &[], jj: Path::new("/bin/true"), config: &root,
                config_home: &root, push: startup.map(|path: &str| (path, &grant)), after_author_update: None,
            };
            let mut request = Request { version: PROTOCOL_VERSION,
                mode: if inspect { RequestMode::Inspect } else { RequestMode::Mutate }, cwd: here.into(),
                argv: ["git", "push", "--remote", "origin", "--named", "dev/topic=@-"].map(str::to_owned).into(),
                agent_split: None, user: None, email: None,
            };
            if select { request.argv.extend(["--repository".into(), active.root.clone()]); }
            execute_with_runtime(&request, &policy, source.as_raw_fd(), &workspaces, root.to_str().unwrap(), &runtime,
                Instant::now() + Duration::from_secs(2), None)
        };
        let startup = Some(active.root.as_str());
        let denied = [
            (None, active.root.as_str(), false, false, "push is not enabled"),
            (startup, secondary.root.as_str(), false, false, "active checkout"),
            (startup, linked.root.as_str(), false, false, "active checkout"),
            (Some(linked.root.as_str()), linked.root.as_str(), false, false, "linked workspace"),
            (startup, active.root.as_str(), true, false, "mutation mode"),
            (startup, active.root.as_str(), false, true, "repository selectors"),
            (startup, linked.root.as_str(), false, true, "repository selectors"),
        ];
        for (startup, here, inspect, select, reason) in denied {
            let response = admission(startup, here, inspect, select);
            assert_eq!(response.exit, 2, "unexpectedly admitted {here}, inspect={inspect}, select={select}");
            assert!(response.stderr.contains(reason), "{}", response.stderr);
        }
        let response = admission(startup, active.root.as_str(), false, false);
        assert_eq!(response.exit, 0, "eligible request did not reach the child: {}", response.stderr);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn command_policy_declares_author_update_effects() {
        let policy = policy::Policy::load(Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/policy.toml"))).unwrap();
        assert!(policy.validate(&["commit".into()]).unwrap().updates_author);
        assert!(policy.validate(&["split".into()]).unwrap().updates_author);
        assert!(!policy.validate(&["status".into()]).unwrap().updates_author);

        let command = author_update_command("agent", "agent@example.test");
        let args: Vec<_> = command
            .get_args()
            .map(|arg| arg.to_string_lossy().into_owned())
            .collect();
        assert!(args.ends_with(&[
            "metaedit".into(),
            "--update-author".into(),
            "-r".into(),
            "@".into(),
            "--quiet".into(),
        ]));
    }

    #[test]
    fn inspection_rejects_agent_split_before_staging_a_patch() {
        let policy = policy::Policy::load(Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/policy.toml"))).unwrap();
        let root = File::open("/tmp").unwrap();
        let request = Request {
            version: PROTOCOL_VERSION,
            mode: RequestMode::Inspect,
            cwd: "/home/codex/src/other".into(),
            argv: Vec::new(),
            agent_split: Some(AgentSplit {
                patch: "patch".into(),
                message: "message".into(),
                revision: "@".into(),
            }),
            user: None,
            email: None,
        };
        let response = execute(&request, &policy, root.as_raw_fd(), &[], "/tmp", None);
        assert_eq!(2, response.exit);
        assert!(response.stderr.contains("agent split is not allowed"));
    }

    pub(super) fn real_jj() -> Option<PathBuf> {
        env::var_os("JJ_PROXY_TEST_JJ").or_else(|| env::var_os("DOTFILES_TEST_JJ_REAL"))
            .map(PathBuf::from)
    }

    fn native(jj: &Path, root: &Path, args: &[&str]) -> String {
        let output = Command::new(jj).args(args).current_dir(env::temp_dir())
            .env_clear().env("HOME", root).env("XDG_CONFIG_HOME", root.join("config"))
            .output().unwrap();
        assert!(output.status.success(), "{args:?}: {}", String::from_utf8_lossy(&output.stderr));
        String::from_utf8(output.stdout).unwrap()
    }

    fn test_authority(root: &Path, name: &str) -> Workspace {
        let repo = root.join(name);
        Workspace { root: repo.to_str().unwrap().into(), git_dir: repo.join(".jj/repo/store/git").to_str().unwrap().into(),
            common_dir: repo.join(".jj/repo/store/git").to_str().unwrap().into(),
            jj_repo: repo.join(".jj/repo").to_str().unwrap().into(), lock: root.join(format!("{name}.lock")).to_str().unwrap().into() }
    }

    #[test]
    fn real_jj_commit_uses_trusted_identity_without_a_request_override() {
        let Some(jj) = real_jj() else { eprintln!("SKIP commit identity: no real JJ"); return; };
        let root = env::temp_dir().join(format!("jj-proxy-default-identity-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        let root = fs::canonicalize(root).unwrap();
        let project = root.join("project");
        let config_home = root.join("config");
        fs::create_dir_all(config_home.join("jj")).unwrap();
        fs::write(config_home.join("jj/config.toml"),
            "[user]\nname = 'Previous author'\nemail = 'previous@example.test'\n").unwrap();
        native(&jj, &root, &["git", "init", "--no-colocate", project.to_str().unwrap()]);
        let authority = test_authority(&root, "project");
        fs::write(&authority.lock, "").unwrap();
        let source = File::open(&root).unwrap();
        let config = root.join("trusted.toml");
        fs::write(&config, "[user]\nname = 'Trusted default'\nemail = 'trusted@example.test'\n").unwrap();
        let runtime = Runtime { source: &root, work: None, mounts: &[], jj: &jj, config: &config,
            config_home: &config_home, push: None, after_author_update: None };
        let policy = policy::Policy::load(Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/policy.toml"))).unwrap();
        let signatures = |revision| native(&jj, &root, &["-R", project.to_str().unwrap(), "--ignore-working-copy",
            "log", "--no-graph", "-r", revision, "-T",
            r#"author.name() ++ " <" ++ author.email() ++ ">\n" ++ committer.name() ++ " <" ++ committer.email() ++ ">""#]);
        assert_eq!("Previous author <previous@example.test>\nPrevious author <previous@example.test>", signatures("@"));
        for (request_identity, expected) in [
            (None, "Trusted default <trusted@example.test>"),
            (Some(("Pi test-model", "model@example.test")), "Pi test-model <model@example.test>"),
        ] {
            fs::write(project.join("tracked"), expected).unwrap();
            let run = |mode, args: &[&str]| {
                let request = Request { version: PROTOCOL_VERSION, mode, cwd: project.to_str().unwrap().into(),
                    argv: args.iter().map(|arg| (*arg).into()).collect(), agent_split: None,
                    user: request_identity.map(|(user, _)| user.into()), email: request_identity.map(|(_, email)| email.into()) };
                execute_with_runtime(&request, &policy, source.as_raw_fd(), std::slice::from_ref(&authority),
                    root.to_str().unwrap(), &runtime, Instant::now() + Duration::from_secs(5), None)
            };
            let response = run(RequestMode::Mutate, &["commit", "-m", expected]);
            assert_eq!(0, response.exit, "{}", response.stderr);
            assert_eq!(format!("{expected}\n{expected}"), signatures("@-"));
            let name = run(RequestMode::Inspect, &["config", "get", "user.name"]);
            let email = run(RequestMode::Inspect, &["config", "get", "user.email"]);
            assert_eq!(0, name.exit, "{}", name.stderr);
            assert_eq!(0, email.exit, "{}", email.stderr);
            assert_eq!(expected, format!("{} <{}>", name.stdout.trim(), email.stdout.trim()));
            assert_eq!("Trusted default <trusted@example.test>\nTrusted default <trusted@example.test>", signatures("@"));
        }
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn real_jj_help_preserves_output_without_mutation_authority_or_hooks() {
        let Some(jj) = real_jj() else { eprintln!("SKIP command help: no real JJ"); return; };
        let root = env::temp_dir().join(format!("jj-proxy-help-{}", std::process::id()));
        fs::create_dir_all(&root).unwrap();
        let root = fs::canonicalize(root).unwrap();
        let project = root.join("project");
        native(&jj, &root, &["git", "init", "--no-colocate", project.to_str().unwrap()]);
        let workspaces = vec![test_authority(&root, "project")];
        fs::write(&workspaces[0].lock, "").unwrap();
        let source = File::open(&root).unwrap();
        let config = root.join("trusted.toml");
        fs::write(&config, include_str!("../jj.toml")).unwrap();
        let config_home = root.join("config");
        fs::create_dir_all(&config_home).unwrap();
        let runtime = Runtime { source: &root, work: None, mounts: &[], jj: &jj, config: &config,
            config_home: &config_home, push: None, after_author_update: Some(&|| panic!("help ran an author hook")) };
        let policy = policy::Policy::load(Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/policy.toml"))).unwrap();
        let operation_log = || native(&jj, &root, &["-R", project.to_str().unwrap(), "--ignore-working-copy",
            "op", "log", "--no-graph", "-T", "id"]);
        let before = operation_log();
        fs::write(project.join("unsnapshotted"), "disk edit\n").unwrap();
        let lock = acquire_lock(Path::new(&workspaces[0].lock), Instant::now() + Duration::from_secs(1)).unwrap();
        let run_with_deadline = |args: &[&str], mode, deadline| {
            let request = Request { version: PROTOCOL_VERSION, mode, cwd: project.to_str().unwrap().into(),
                argv: args.iter().map(|arg| (*arg).into()).collect(), agent_split: None,
                user: Some("Help agent".into()), email: Some("help@example.test".into()) };
            execute_with_runtime(&request, &policy, source.as_raw_fd(), &workspaces,
                root.to_str().unwrap(), &runtime, deadline, None)
        };
        let run = |args: &[&str], mode| run_with_deadline(args, mode, Instant::now() + Duration::from_secs(5));
        for mode in [RequestMode::Mutate, RequestMode::Inspect] {
            for args in [&["tag", "--help"][..], &["tag", "-h"], &["tag", "delete", "--help"], &["commit", "-h"]] {
                let expected_args = [["--no-pager", "--color=never"].as_slice(), args].concat();
                let response = run(args, mode);
                assert_eq!(0, response.exit, "{args:?}: {}", response.stderr);
                assert_eq!(native(&jj, &root, &expected_args), response.stdout, "{args:?}");
            }
            let response = run(&["tag", "delete", "not-a-subcommand", "--help"], mode);
            assert_eq!(2, response.exit);
            assert!(response.stderr.contains("command is not allowed"), "{}", response.stderr);
            let response = run(&["tag", "delete", "a-tag"], mode);
            assert_eq!(2, response.exit);
            assert!(response.stderr.contains("command is not allowed"), "{}", response.stderr);
        }
        // A failed command-path check doesn't revoke an existing permission.
        let args = ["log", "src", "--help"];
        let response = run(&args, RequestMode::Inspect);
        assert_eq!(0, response.exit, "{}", response.stderr);
        let expected_args = [["--no-pager", "--color=never"].as_slice(), &args].concat();
        assert_eq!(native(&jj, &root, &expected_args), response.stdout);
        let response = run_with_deadline(&["commit", "-h"], RequestMode::Mutate, Instant::now());
        assert_eq!(124, response.exit, "{}", response.stderr);
        assert!(response.stderr.contains("deadline exceeded"), "{}", response.stderr);
        assert_eq!(before, operation_log(), "help changed repository operations");
        drop(lock);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn real_jj_operation_selection_is_read_only_even_with_mutation_authority() {
        let Some(jj) = real_jj() else { eprintln!("SKIP operation selection: no real JJ"); return; };
        let root = env::temp_dir().join(format!("jj-proxy-operation-{}", std::process::id()));
        fs::create_dir_all(&root).unwrap();
        let root = fs::canonicalize(root).unwrap();
        let project = root.join("project");
        native(&jj, &root, &["git", "init", "--no-colocate", project.to_str().unwrap()]);
        let workspaces = vec![test_authority(&root, "project")];
        fs::write(&workspaces[0].lock, "").unwrap();
        let source = File::open(&root).unwrap();
        let config = root.join("trusted.toml");
        fs::write(&config, include_str!("../jj.toml")).unwrap();
        let config_home = root.join("config");
        fs::create_dir_all(&config_home).unwrap();
        let runtime = Runtime { source: &root, work: None, mounts: &[], jj: &jj, config: &config,
            config_home: &config_home, push: None, after_author_update: None };
        let policy = policy::Policy::load(Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/policy.toml"))).unwrap();
        let before = native(&jj, &root, &["-R", project.to_str().unwrap(), "--ignore-working-copy",
            "op", "log", "--no-graph", "-T", "id"]);
        fs::write(project.join("unsnapshotted"), "disk edit\n").unwrap();
        let lock = acquire_lock(Path::new(&workspaces[0].lock), Instant::now() + Duration::from_secs(1)).unwrap();
        let run = |args: &[&str], mode| {
            let request = Request { version: PROTOCOL_VERSION, mode, cwd: project.to_str().unwrap().into(),
                argv: args.iter().map(|arg| (*arg).into()).collect(), agent_split: None,
                user: Some("Inspection agent".into()), email: Some("inspect@example.test".into()) };
            execute_with_runtime(&request, &policy, source.as_raw_fd(), &workspaces,
                root.to_str().unwrap(), &runtime, Instant::now() + Duration::from_secs(5), None)
        };
        for mode in [RequestMode::Mutate, RequestMode::Inspect] {
            for args in [
                vec!["--at-op", "@-", "log", "--no-graph", "-T", "commit_id"],
                vec!["op", "--at-operation=@-", "show"],
                vec!["-R", ".", "file", "list", "--at-op=@"],
            ] {
                let response = run(&args, mode);
                assert_eq!(0, response.exit, "{args:?}: {}", response.stderr);
                assert!(!response.stdout.contains("unsnapshotted"));
            }
            let response = run(&["--at-op=@", "squash"], mode);
            assert_eq!(2, response.exit);
            assert!(response.stderr.contains("command is not allowed"), "{}", response.stderr);
        }
        assert_eq!(before, native(&jj, &root, &["-R", project.to_str().unwrap(), "--ignore-working-copy",
            "op", "log", "--no-graph", "-T", "id"]), "inspection changed repository operations");
        drop(lock);
        // The same request without an operation selector retains snapshot behavior.
        let response = run(&["status"], RequestMode::Mutate);
        assert_eq!(0, response.exit, "{}", response.stderr);
        assert!(response.stdout.contains("unsnapshotted"));
        assert_ne!(before, native(&jj, &root, &["-R", project.to_str().unwrap(), "--ignore-working-copy",
            "op", "log", "--no-graph", "-T", "id"]));
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn work_root_linked_workspace_and_rejections() {
        let Some(jj) = real_jj() else { eprintln!("SKIP work root sequence: no real JJ"); return; };
        let root = env::temp_dir().join(format!("jj-proxy-work-root-{}", std::process::id()));
        fs::create_dir_all(root.join("src")).unwrap();
        fs::create_dir_all(root.join("work/volume")).unwrap();
        let root = fs::canonicalize(root).unwrap();
        let src = root.join("src");
        let work = root.join("work");
        native(&jj, &root, &["git", "init", "--no-colocate", src.join("project").to_str().unwrap()]);
        fs::write(src.join("project.lock"), "").unwrap();
        let workspaces = vec![test_authority(&src, "project")];
        let source = File::open(&src).unwrap();
        let config = root.join("trusted.toml");
        fs::write(&config, include_str!("../jj.toml")).unwrap();
        let config_home = root.join("config");
        fs::create_dir_all(&config_home).unwrap();
        let runtime = Runtime { source: &src, work: Some(&work), mounts: &[], jj: &jj, config: &config, config_home: &config_home, push: None, after_author_update: None };
        let policy = policy::Policy::load(Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/policy.toml"))).unwrap();
        let run = |cwd: &Path, args: &[&str]| {
            let request = Request { version: PROTOCOL_VERSION, mode: RequestMode::Mutate, cwd: cwd.to_str().unwrap().into(),
                argv: args.iter().map(|s| (*s).into()).collect(), agent_split: None, user: None, email: None };
            execute_with_runtime(&request, &policy, source.as_raw_fd(), &workspaces,
                root.to_str().unwrap(), &runtime, Instant::now() + Duration::from_secs(10), None)
        };
        let linked = work.join("volume/linked");
        let response = run(&src.join("project"), &["workspace", "add", "--no-colocate", "--name", "linked", linked.to_str().unwrap()]);
        assert_eq!(0, response.exit, "{}", response.stderr);
        fs::write(linked.join("edited"), "volume edit\n").unwrap();
        let response = run(&linked, &["commit", "-m", "Record volume edit"]);
        assert_eq!(0, response.exit, "{}", response.stderr);
        assert_eq!("volume edit\n", native(&jj, &root, &["-R", linked.to_str().unwrap(), "file", "show", "-r", "@-", "root:edited"]));
        let response = run(&src.join("project"), &["-R", linked.to_str().unwrap(), "status"]);
        assert_eq!(0, response.exit, "{}", response.stderr);
        std::os::unix::fs::symlink(&linked, work.join("alias")).unwrap();
        assert_eq!(2, run(&work.join("alias"), &["status"]).exit);
        assert_eq!(2, run(&root, &["status"]).exit);
        let independent = work.join("volume/independent");
        native(&jj, &root, &["git", "init", independent.to_str().unwrap()]);
        assert_eq!(2, run(&independent, &["commit", "-m", "Denied"]).exit);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn sparse_patterns_can_change_only_in_work_volume_linked_workspaces() {
        let Some(jj) = real_jj() else { eprintln!("SKIP sparse workspace sequence: no real JJ"); return; };
        let root = env::temp_dir().join(format!("jj-proxy-sparse-workspace-{}", std::process::id()));
        fs::create_dir_all(root.join("src")).unwrap();
        fs::create_dir_all(root.join("work/volume")).unwrap();
        let root = fs::canonicalize(root).unwrap();
        let src = root.join("src");
        let work = root.join("work");
        let main = src.join("project");
        let linked = work.join("volume/linked");
        let host_linked = src.join("host-linked");
        let main_path = main.to_str().unwrap();
        let linked_path = linked.to_str().unwrap();
        let host_linked_path = host_linked.to_str().unwrap();
        native(&jj, &root, &["git", "init", "--no-colocate", main_path]);
        for name in ["included", "excluded"] {
            fs::write(main.join(name), name).unwrap();
        }
        native(&jj, &root, &["-R", main_path, "new"]);
        native(&jj, &root, &["-R", main_path, "workspace", "add", "--no-colocate", host_linked_path]);
        let workspaces = [test_authority(&src, "project")];
        fs::write(&workspaces[0].lock, "").unwrap();
        let source = File::open(&src).unwrap();
        let config = root.join("trusted.toml");
        fs::write(&config, include_str!("../jj.toml")).unwrap();
        let config_home = root.join("config");
        fs::create_dir_all(&config_home).unwrap();
        let runtime = Runtime { source: &src, work: Some(&work), mounts: &[], jj: &jj, config: &config,
            config_home: &config_home, push: None, after_author_update: None };
        let policy = policy::Policy::parse(include_str!("../policy.toml")).unwrap();
        let run = |cwd: &str, mode, args: &[&str]| {
            let request = Request { version: PROTOCOL_VERSION, mode, cwd: cwd.into(),
                argv: args.iter().map(|arg| (*arg).into()).collect(), agent_split: None, user: None, email: None };
            execute_with_runtime(&request, &policy, source.as_raw_fd(), &workspaces,
                root.to_str().unwrap(), &runtime, Instant::now() + Duration::from_secs(10), None)
        };

        let before = run(main_path, RequestMode::Inspect, &["sparse", "list"]);
        assert_eq!(0, before.exit, "{}", before.stderr);
        let created = run(main_path, RequestMode::Mutate, &[
            "workspace", "add", "--no-colocate", "--sparse-patterns", "empty", linked_path,
        ]);
        assert_eq!(0, created.exit, "{}", created.stderr);
        assert!(!linked.join("included").exists());
        assert!(!linked.join("excluded").exists());

        for (cwd, mode, args) in [
            (main_path, RequestMode::Mutate, vec!["sparse", "set", "--clear"]),
            (linked_path, RequestMode::Mutate, vec!["-R", main_path, "sparse", "set", "--clear"]),
            (linked_path, RequestMode::Mutate, vec!["-R", main_path, "sparse", "reset"]),
            (host_linked_path, RequestMode::Mutate, vec!["sparse", "set", "--clear"]),
            (linked_path, RequestMode::Inspect, vec!["sparse", "set", "--add", "excluded"]),
            (linked_path, RequestMode::Mutate, vec!["--at-op=@", "sparse", "set", "--add", "excluded"]),
        ] {
            let denied = run(cwd, mode, &args);
            assert_eq!(2, denied.exit, "{args:?}: {}", denied.stderr);
            assert!(denied.stderr.contains("command is not allowed"), "{args:?}: {}", denied.stderr);
        }

        let added = run(linked_path, RequestMode::Mutate, &["sparse", "set", "--add", "included"]);
        assert_eq!(0, added.exit, "{}", added.stderr);
        assert_eq!("included", fs::read_to_string(linked.join("included")).unwrap());
        assert!(!linked.join("excluded").exists());
        let reselected = run(main_path, RequestMode::Mutate, &[
            "-R", linked_path, "sparse", "set", "--clear", "--add", "excluded",
        ]);
        assert_eq!(0, reselected.exit, "{}", reselected.stderr);
        assert!(!linked.join("included").exists());
        assert_eq!("excluded", fs::read_to_string(linked.join("excluded")).unwrap());
        let listed = run(linked_path, RequestMode::Inspect, &["sparse", "list"]);
        assert_eq!(0, listed.exit, "{}", listed.stderr);
        assert_eq!("excluded", listed.stdout.trim());
        let reset = run(linked_path, RequestMode::Mutate, &["sparse", "reset"]);
        assert_eq!(0, reset.exit, "{}", reset.stderr);
        assert_eq!("included", fs::read_to_string(linked.join("included")).unwrap());
        assert_eq!("excluded", fs::read_to_string(linked.join("excluded")).unwrap());
        assert!(main.join("included").is_file() && main.join("excluded").is_file());
        assert!(host_linked.join("included").is_file() && host_linked.join("excluded").is_file());
        let after = run(main_path, RequestMode::Inspect, &["sparse", "list"]);
        assert_eq!(0, after.exit, "{}", after.stderr);
        assert_eq!(before.stdout, after.stdout);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn real_jj_linked_workspace_create_edit_and_record() {
        let Some(jj) = real_jj() else { eprintln!("SKIP linked workspace sequence: no real JJ"); return; };
        let root = env::temp_dir().join(format!("jj-proxy-linked-{}", std::process::id()));
        fs::create_dir_all(&root).unwrap();
        let root = fs::canonicalize(root).unwrap();
        native(&jj, &root, &["git", "init", "--no-colocate", root.join("project").to_str().unwrap()]);
        fs::write(root.join("project.lock"), "").unwrap();
        fs::write(root.join("trusted.toml"), include_str!("../jj.toml")).unwrap();
        let workspaces = vec![test_authority(&root, "project")];
        let source = File::open(&root).unwrap();
        let config = root.join("trusted.toml");
        let config_home = root.join("config");
        fs::create_dir_all(&config_home).unwrap();
        let runtime = Runtime { source: &root, work: None, mounts: &[], jj: &jj, config: &config, config_home: &config_home, push: None, after_author_update: None };
        let policy = policy::Policy::load(Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/policy.toml"))).unwrap();
        let run = |cwd: &str, args: &[&str]| {
            let request = Request { version: PROTOCOL_VERSION, mode: RequestMode::Mutate,
                cwd: root.join(cwd).to_str().unwrap().into(), argv: args.iter().map(|arg| (*arg).into()).collect(),
                agent_split: None, user: Some("Linked agent".into()), email: Some("linked@example.test".into()) };
            execute_with_runtime(&request, &policy, source.as_raw_fd(), &workspaces,
                root.to_str().unwrap(), &runtime, Instant::now() + Duration::from_secs(10), None)
        };
        fs::create_dir(root.join("project/target")).unwrap();
        let response = run("project", &["workspace", "add", "--no-colocate", "--name", "linked", "target/linked"]);
        assert_eq!(0, response.exit, "{}", response.stderr);
        let linked = root.join("project/target/linked");
        fs::write(linked.join("edited"), "linked workspace edit\n").unwrap();
        let response = run("project/target/linked", &["status"]);
        assert_eq!(0, response.exit, "{}", response.stderr);
        assert!(response.stdout.contains("edited"), "status omitted the disk edit: {}", response.stdout);
        let response = run("project", &["-R", "target/linked", "diff", "--name-only"]);
        assert_eq!(0, response.exit, "{}", response.stderr);
        assert_eq!("target/linked/edited", response.stdout.trim());
        // Snapshotting through a linked workspace uses its backing store's lock.
        let lock = acquire_lock(Path::new(&workspaces[0].lock), Instant::now() + Duration::from_secs(1)).unwrap();
        let request = Request { version: PROTOCOL_VERSION, mode: RequestMode::Mutate, cwd: linked.to_str().unwrap().into(),
            argv: vec!["status".into()], agent_split: None, user: None, email: None };
        let blocked = execute_with_runtime(&request, &policy, source.as_raw_fd(), &workspaces,
            root.to_str().unwrap(), &runtime, Instant::now() + Duration::from_millis(50), None);
        assert_eq!(2, blocked.exit);
        assert!(blocked.stderr.contains("lock"), "{}", blocked.stderr);
        drop(lock);
        let response = run("project/target/linked", &["commit", "-m", "Record linked edit"]);
        assert_eq!(0, response.exit, "{}", response.stderr);
        assert_eq!("linked workspace edit\n", native(&jj, &root, &["-R", linked.to_str().unwrap(), "file", "show", "-r", "@-", "root:edited"]));
        assert_eq!("Linked agent|Linked agent", native(&jj, &root, &["-R", linked.to_str().unwrap(), "log", "-r", "@-", "--no-graph", "-T", "author.name() ++ \"|\" ++ committer.name()"]));
        // An independent repository nested under the same writable root has no authority.
        let independent = root.join("project/independent");
        native(&jj, &root, &["git", "init", independent.to_str().unwrap()]);
        let response = run("project/independent", &["commit", "-m", "Denied"]);
        assert_eq!(2, response.exit);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn real_jj_nested_independent_startup_roots_select_the_requested_repository() {
        let Some(jj) = real_jj() else { eprintln!("SKIP nested independent startup roots: no real JJ"); return; };
        let root = env::temp_dir().join(format!("jj-proxy-family-{}", std::process::id()));
        fs::create_dir_all(&root).unwrap();
        let root = fs::canonicalize(root).unwrap();
        for name in ["family", "family/platform", "family/sibling", "family/unlisted"] {
            native(&jj, &root, &["git", "init", "--no-colocate", root.join(name).to_str().unwrap()]);
        }
        let workspaces: Vec<_> = ["family/platform", "family", "family/sibling"].iter()
            .map(|name| test_authority(&root, name)).collect();
        for workspace in &workspaces { fs::write(&workspace.lock, "").unwrap(); }
        let config = root.join("trusted.toml");
        fs::write(&config, include_str!("../jj.toml")).unwrap();
        let config_home = root.join("config");
        fs::create_dir_all(&config_home).unwrap();
        let runtime = Runtime { source: &root, work: None, mounts: &[], jj: &jj, config: &config,
            config_home: &config_home, push: None, after_author_update: None };
        let policy = policy::Policy::load(Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/policy.toml"))).unwrap();
        let source = File::open(&root).unwrap();
        let run = |args: &[&str]| {
            let request = Request { version: PROTOCOL_VERSION, mode: RequestMode::Mutate,
                cwd: workspaces[0].root.clone(), argv: args.iter().map(|arg| (*arg).into()).collect(),
                agent_split: None, user: None, email: None };
            execute_with_runtime(&request, &policy, source.as_raw_fd(), &workspaces,
                root.to_str().unwrap(), &runtime, Instant::now() + Duration::from_secs(10), None)
        };
        for (args, expected) in [
            (vec!["commit", "-m", "platform change"], "platform change"),
            (vec!["-R", "..", "commit", "-m", "parent change"], "parent change"),
            (vec!["-R", "../sibling", "commit", "-m", "sibling change"], "sibling change"),
        ] {
            let response = run(&args);
            assert_eq!(0, response.exit, "{expected}: {}", response.stderr);
        }
        for (workspace, expected) in workspaces.iter().zip(["platform change", "parent change", "sibling change"]) {
            assert_eq!(expected, native(&jj, &root, &["-R", &workspace.root, "log", "-r", "@-", "--no-graph", "-T", "description.first_line()"]));
        }
        let denied = run(&["-R", "../unlisted", "commit", "-m", "denied"]);
        assert_eq!(2, denied.exit, "unlisted repository mutation succeeded: {}", denied.stderr);
        assert!(denied.stderr.contains("command is not allowed"), "{}", denied.stderr);
        let inspection = run(&["-R", "../unlisted", "status"]);
        assert_eq!(0, inspection.exit, "unlisted repository inspection failed: {}", inspection.stderr);
        assert!(!native(&jj, &root, &["-R", root.join("family/unlisted").to_str().unwrap(), "log", "--no-graph", "-T", "description"])
            .contains("denied"));
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn real_jj_shared_store_startup_roots_snapshot_through_either_selector() {
        let Some(jj) = real_jj() else { eprintln!("SKIP shared-store startup roots: no real JJ"); return; };
        let root = env::temp_dir().join(format!("jj-proxy-startup-roots-{}", std::process::id()));
        fs::create_dir_all(&root).unwrap();
        let root = fs::canonicalize(root).unwrap();
        native(&jj, &root, &["git", "init", "--no-colocate", root.join("project").to_str().unwrap()]);
        let main = test_authority(&root, "project");
        let child_root = root.join("project/target/linked");
        fs::create_dir_all(child_root.parent().unwrap()).unwrap();
        native(&jj, &root, &["-R", &main.root, "workspace", "add", "--no-colocate", child_root.to_str().unwrap()]);
        let child = Workspace { root: child_root.to_str().unwrap().into(), ..main.clone() };
        fs::write(&main.lock, "").unwrap();
        let config = root.join("trusted.toml");
        fs::write(&config, include_str!("../jj.toml")).unwrap();
        let config_home = root.join("config");
        fs::create_dir_all(&config_home).unwrap();
        let runtime = Runtime { source: &root, work: None, mounts: &[], jj: &jj, config: &config,
            config_home: &config_home, push: None, after_author_update: None };
        let policy = policy::Policy::load(Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/policy.toml"))).unwrap();
        let source = File::open(&root).unwrap();
        for (order, workspaces) in [[child.clone(), main.clone()], [main.clone(), child.clone()]].iter().enumerate() {
            for selected in [&main, &child] {
                let name = format!("startup-edit-{order}");
                fs::write(Path::new(&selected.root).join(&name), "disk edit\n").unwrap();
                let request = Request { version: PROTOCOL_VERSION, mode: RequestMode::Mutate, cwd: child.root.clone(),
                    argv: vec!["-R".into(), selected.root.clone(), "status".into()],
                    agent_split: None, user: None, email: None };
                let response = execute_with_runtime(&request, &policy, source.as_raw_fd(), workspaces,
                    root.to_str().unwrap(), &runtime, Instant::now() + Duration::from_secs(10), None);
                assert_eq!(0, response.exit, "{}: {}", selected.root, response.stderr);
                assert!(response.stdout.contains(&name), "snapshot omitted edit: {}", response.stdout);
            }
        }
        fs::remove_dir_all(root).unwrap();
    }

    /// Two independent request-owner processes exercise the real orchestration,
    /// real JJ attribution and the same flock inode. Container mount enforcement
    /// remains the container suite's responsibility.
    #[test]
    fn real_jj_cross_workspace_and_cross_process_sequences() {
        let Some(jj) = real_jj() else { eprintln!("SKIP real JJ sequence: no JJ_PROXY_TEST_JJ or DOTFILES_TEST_JJ_REAL"); return; };
        let child = env::var("JJ_PROXY_SEQUENCE_CHILD").ok();
        let root = if let Some(path) = env::var_os("JJ_PROXY_SEQUENCE_ROOT") { PathBuf::from(path) } else {
            env::temp_dir().join(format!("jj-proxy-sequence-{}", std::process::id()))
        };
        if let Some(role) = child {
            let workspaces = vec![test_authority(&root, "project"), test_authority(&root, "relocated")];
            let policy = policy::Policy::load(Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/policy.toml"))).unwrap();
            let config = root.join("trusted.toml");
            let config_home = root.join("config");
            let pause = || {
                fs::write(root.join("paused"), "author hook complete").unwrap();
                while !root.join("release").exists() { thread::sleep(Duration::from_millis(10)); }
            };
            let runtime = Runtime { source: &root, work: None, mounts: &[], jj: &jj, config: &config, config_home: &config_home,
                push: None, after_author_update: if role == "A" { Some(&pause) } else { None } };
            let argv: Vec<String> = match role.as_str() {
                "A" => ["-R", "../relocated", "commit", "root:selected", "-m", "A commit"].into_iter().map(str::to_owned).collect(),
                "B" => ["-R", "../relocated", "commit", "root:second", "-m", "B commit"].into_iter().map(str::to_owned).collect(),
                "new" => ["-R", "../relocated", "bookmark", "create", "nonhook"].into_iter().map(str::to_owned).collect(),
                "independent" => ["new", "-m", "independent"].into_iter().map(str::to_owned).collect(),
                _ => panic!("unknown role"),
            };
            let request = Request { version: PROTOCOL_VERSION, mode: RequestMode::Mutate, cwd: root.join("project").to_str().unwrap().into(),
                argv, agent_split: None, user: Some(format!("Agent {role}")), email: Some(format!("{role}@example.test")) };
            let source = File::open(&root).unwrap();
            let response = execute_with_runtime(&request, &policy, source.as_raw_fd(), &workspaces,
                root.to_str().unwrap(), &runtime, Instant::now() + Duration::from_secs(20), None);
            assert_eq!(0, response.exit, "{}", response.stderr);
            fs::write(root.join(format!("done-{role}")), "done").unwrap();
            return;
        }
        fs::create_dir_all(&root).unwrap();
        let root = fs::canonicalize(root).unwrap();
        fs::write(root.join("trusted.toml"), include_str!("../jj.toml")).unwrap();
        for name in ["project", "relocated"] {
            native(&jj, &root, &["git", "init", root.join(name).to_str().unwrap()]);
            fs::write(root.join(format!("{name}.lock")), "").unwrap();
        }
        for name in ["selected", "second", "unrelated"] { fs::write(root.join("relocated").join(name), name).unwrap(); }
        fs::write(root.join("project/project-only"), "project").unwrap();
        let workspaces = vec![test_authority(&root, "project"), test_authority(&root, "relocated")];
        let source = File::open(&root).unwrap();
        let config = root.join("trusted.toml");
        let config_home = root.join("config");
        fs::create_dir_all(&config_home).unwrap();
        let runtime = Runtime { source: &root, work: None, mounts: &[], jj: &jj, config: &config, config_home: &config_home, push: None, after_author_update: None };
        let policy = policy::Policy::load(Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/policy.toml"))).unwrap();
        let request_for = |cwd: &str, args: &[&str]| Request { version: PROTOCOL_VERSION, mode: RequestMode::Mutate,
            cwd: root.join(cwd).to_str().unwrap().into(), argv: args.iter().map(|arg| (*arg).into()).collect(),
            agent_split: None, user: Some("Agent selector".into()), email: Some("selector@example.test".into()) };
        // Native JJ interprets a plain fileset from the invocation cwd, not -R.
        // Preserve that error rather than silently committing target-relative files.
        let relative = request_for("project", &["-R", "../relocated", "commit", "selected", "-m", "must not commit"]);
        let native_failure = Command::new(&jj).args(["--no-pager", "--color=never", "--config-file"])
            .arg(&config).args(&relative.argv).current_dir(root.join("project"))
            .env_clear().env("HOME", &root).env("XDG_CONFIG_HOME", &config_home).output().unwrap();
        let proxy_failure = execute_with_runtime(&relative, &policy, source.as_raw_fd(), &workspaces,
            root.to_str().unwrap(), &runtime, Instant::now() + Duration::from_secs(5), None);
        assert!(!native_failure.status.success(), "native JJ unexpectedly accepted invocation-relative fileset");
        assert_ne!(0, proxy_failure.exit);
        assert_eq!(String::from_utf8(native_failure.stderr).unwrap(), proxy_failure.stderr);
        // Reverse direction, absolute selector, relocated invocation cwd. Hooks
        // must not snapshot or reattribute the invoking dotfiles workspace.
        let relocated_before = native(&jj, &root, &["-R", root.join("relocated").to_str().unwrap(), "--ignore-working-copy", "op", "log", "--no-graph", "-T", "id"]);
        let reverse = request_for("relocated", &["-R", root.join("project").to_str().unwrap(), "commit", "root:project-only", "-m", "reverse selector"]);
        let response = execute_with_runtime(&reverse, &policy, source.as_raw_fd(), &workspaces,
            root.to_str().unwrap(), &runtime, Instant::now() + Duration::from_secs(5), None);
        assert_eq!(0, response.exit, "{}", response.stderr);
        assert_eq!(relocated_before, native(&jj, &root, &["-R", root.join("relocated").to_str().unwrap(), "--ignore-working-copy", "op", "log", "--no-graph", "-T", "id"]));
        let launch = |role: &str| Command::new(env::current_exe().unwrap())
            .args(["--exact", "tests::real_jj_cross_workspace_and_cross_process_sequences", "--nocapture"])
            .env("JJ_PROXY_SEQUENCE_CHILD", role).env("JJ_PROXY_SEQUENCE_ROOT", &root)
            .env("JJ_PROXY_TEST_JJ", &jj).stdout(Stdio::piped()).stderr(Stdio::piped()).spawn().unwrap();
        let project_before = native(&jj, &root, &["-R", root.join("project").to_str().unwrap(), "--ignore-working-copy", "op", "log", "--no-graph", "-T", "id"]);
        let a = launch("A");
        let until = Instant::now() + Duration::from_secs(10);
        while !root.join("paused").exists() { assert!(Instant::now() < until, "A did not reach post-prehook state"); thread::sleep(Duration::from_millis(10)); }
        let target_before = native(&jj, &root, &["-R", root.join("relocated").to_str().unwrap(), "--ignore-working-copy", "op", "log", "--no-graph", "-T", "id"]);
        let waiting = request_for("project", &["-R", "../relocated", "commit", "root:second", "-m", "timed out waiter"]);
        let started = Instant::now();
        let timeout = execute_with_runtime(&waiting, &policy, source.as_raw_fd(), &workspaces,
            root.to_str().unwrap(), &runtime, started + Duration::from_millis(60), None);
        assert_ne!(0, timeout.exit);
        assert!(timeout.stderr.contains("lock deadline exceeded"), "{}", timeout.stderr);
        assert!(started.elapsed() < Duration::from_secs(1));
        assert_eq!(target_before, native(&jj, &root, &["-R", root.join("relocated").to_str().unwrap(), "--ignore-working-copy", "op", "log", "--no-graph", "-T", "id"]), "timed-out waiter ran a prehook or command");
        let mut b = launch("B");
        let mut nonhook = launch("new");
        thread::sleep(Duration::from_millis(150));
        assert!(b.try_wait().unwrap().is_none(), "B entered while A held the sequence");
        assert!(nonhook.try_wait().unwrap().is_none(), "non-hook mutation entered while A held the sequence");
        assert_eq!(target_before, native(&jj, &root, &["-R", root.join("relocated").to_str().unwrap(), "--ignore-working-copy", "op", "log", "--no-graph", "-T", "id"]));
        assert_eq!(project_before, native(&jj, &root, &["-R", root.join("project").to_str().unwrap(), "--ignore-working-copy", "op", "log", "--no-graph", "-T", "id"]), "target hooks mutated the invocation repository");
        let independent = launch("independent").wait_with_output().unwrap();
        assert!(independent.status.success(), "independent repository blocked: {}", String::from_utf8_lossy(&independent.stderr));
        // Independent mutation intentionally changes project history; hooks for
        // A/B must not do so. Compare before starting that explicit mutation.
        assert_ne!(project_before, native(&jj, &root, &["-R", root.join("project").to_str().unwrap(), "--ignore-working-copy", "op", "log", "--no-graph", "-T", "id"]));
        fs::write(root.join("release"), "go").unwrap();
        for owner in [a, b, nonhook] {
            let output = owner.wait_with_output().unwrap();
            assert!(output.status.success(), "request failed: {}", String::from_utf8_lossy(&output.stderr));
        }
        for (message, author, file) in [("A commit", "Agent A", "selected"), ("B commit", "Agent B", "second")] {
            let rev = format!("description(substring:{message:?})");
            assert_eq!(author, native(&jj, &root, &["-R", root.join("relocated").to_str().unwrap(), "log", "--no-graph", "-r", &rev, "-T", "author.name()"]));
            let files = native(&jj, &root, &["-R", root.join("relocated").to_str().unwrap(), "diff", "--from", &format!("({rev})-"), "--to", &rev, "--summary"]);
            assert!(files.contains(file), "missing scoped commit content: {files}");
            assert!(!files.contains("unrelated"), "scoped commit included unrelated file: {files}");
        }
        // Exercise private split through its real editor, relocating only the
        // fixture's trusted tool/config paths (the production script stays the oracle).
        if ["/bin/sh", "/bin/rm", "/bin/cp", "/usr/bin/git"].iter().all(|path| Path::new(path).is_file()) {
            let editor = root.join("split-editor");
            let script = include_str!("../agent-split-editor")
                .replace("patch=/tmp/jj-config/agent-split.patch", &format!("patch={}", config_home.join("agent-split.patch").display()))
                .replace("rm -rf", "/bin/rm -rf").replace("cp -a", "/bin/cp -a").replace("git -C", "/usr/bin/git -C");
            fs::write(&editor, script).unwrap();
            let config_text = include_str!("../jj.toml").replace("program = \"/trusted/bin/sh\"", "program = \"/bin/sh\"")
                .replace("\"/trusted/bin/agent-split-editor\"", &serde_json::to_string(editor.to_str().unwrap()).unwrap());
            fs::write(&config, config_text).unwrap();
            fs::write(root.join("relocated/split-selected"), "split this file\n").unwrap();
            let patch = native(&jj, &root, &["-R", root.join("relocated").to_str().unwrap(), "diff", "--git", "root:split-selected"]);
            let project_before_split = native(&jj, &root, &["-R", root.join("project").to_str().unwrap(), "--ignore-working-copy", "op", "log", "--no-graph", "-T", "id"]);
            let mut split_request = request_for("relocated", &[]);
            split_request.agent_split = Some(AgentSplit { patch, message: "--private dotfiles split".into(), revision: "@".into() });
            let response = execute_with_runtime(&split_request, &policy, source.as_raw_fd(), &workspaces,
                root.to_str().unwrap(), &runtime, Instant::now() + Duration::from_secs(5), None);
            assert_eq!(0, response.exit, "{}", response.stderr);
            assert_eq!(project_before_split, native(&jj, &root, &["-R", root.join("project").to_str().unwrap(), "--ignore-working-copy", "op", "log", "--no-graph", "-T", "id"]));
            let revision = "description(substring:\"private dotfiles split\")";
            assert_eq!("--private dotfiles split\n", native(&jj, &root, &["-R", root.join("relocated").to_str().unwrap(), "log", "--no-graph", "-r", revision, "-T", "description"]));
            assert_eq!("Agent selector", native(&jj, &root, &["-R", root.join("relocated").to_str().unwrap(), "log", "--no-graph", "-r", revision, "-T", "author.name()"]));
            let files = native(&jj, &root, &["-R", root.join("relocated").to_str().unwrap(), "diff", "--from", &format!("({revision})-"), "--to", revision, "--summary"]);
            assert!(files.contains("split-selected")); assert!(!files.contains("unrelated"));
        } else { eprintln!("SKIP native private split: /bin/sh, /bin/rm, /bin/cp or /usr/bin/git unavailable"); }
        fs::remove_dir_all(root).unwrap();
    }


    #[test]
    fn checked_cwd_rejects_relative_and_symlink_namespaces_in_both_modes() {
        let root = env::temp_dir().join(format!("jj-cwd-{}", std::process::id()));
        fs::create_dir_all(root.join("workspace/nested")).unwrap();
        std::os::unix::fs::symlink("workspace", root.join("alias")).unwrap();
        let source = File::open(&root).unwrap();
        assert!(open_cwd(source.as_raw_fd(), "/home/codex/src/workspace/nested", Path::new("/home/codex/src")).is_ok());
        for path in ["workspace", "/tmp", "/home/codex/src/../tmp", "/home/codex/src/workspace/./nested", "/home/codex/src//workspace", "/home/codex/src/alias", "/home/codex/src/workspace/"] {
            assert!(open_cwd(source.as_raw_fd(), path, Path::new("/home/codex/src")).is_err(), "accepted {path}");
        }
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn lock_wait_timeout_and_owner_death_preserve_persistent_inode() {
        if let Some(path) = env::var_os("JJ_PROXY_LOCK_CHILD") {
            let _lock = acquire_lock(Path::new(&path), Instant::now() + Duration::from_secs(5)).unwrap();
            fs::write(Path::new(&path).with_extension("ready"), "locked").unwrap();
            loop { thread::sleep(Duration::from_secs(1)); }
        }
        use std::os::unix::fs::MetadataExt;
        let root = env::temp_dir().join(format!("jj-lock-death-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        let path = root.join("persistent.lock");
        fs::write(&path, "").unwrap();
        let inode = fs::metadata(&path).unwrap().ino();
        let mut owner = Command::new(env::current_exe().unwrap())
            .args(["--exact", "tests::lock_wait_timeout_and_owner_death_preserve_persistent_inode"])
            .env("JJ_PROXY_LOCK_CHILD", &path).stdout(Stdio::null()).spawn().unwrap();
        let deadline = Instant::now() + Duration::from_secs(5);
        while !path.with_extension("ready").exists() { assert!(Instant::now() < deadline); thread::sleep(Duration::from_millis(10)); }
        let started = Instant::now();
        assert!(acquire_lock(&path, started + Duration::from_millis(60)).is_err());
        assert!(started.elapsed() < Duration::from_secs(1));
        owner.kill().unwrap(); owner.wait().unwrap();
        let lock = acquire_lock(&path, Instant::now() + Duration::from_secs(1)).unwrap();
        assert_eq!(inode, lock.metadata().unwrap().ino());
        drop(lock);
        fs::remove_dir_all(root).unwrap();
    }


    #[cfg(target_os = "linux")]
    #[test]
    fn deadline_kills_and_reaps_descendants_before_lease_release() {
        if let Ok(role) = env::var("JJ_PROXY_DEADLINE_CHILD") {
            let root = PathBuf::from(env::var_os("JJ_PROXY_DEADLINE_ROOT").unwrap());
            fs::write(root.join(format!("{role}.pid")), std::process::id().to_string()).unwrap();
            if role == "leader" {
                let _descendant = Command::new(env::current_exe().unwrap())
                    .args(["--exact", "tests::deadline_kills_and_reaps_descendants_before_lease_release"])
                    .env("JJ_PROXY_DEADLINE_CHILD", "descendant").spawn().unwrap();
            }
            loop { thread::sleep(Duration::from_secs(1)); }
        }
        let root = env::temp_dir().join(format!("jj-deadline-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        let lock_path = root.join("lease.lock"); fs::write(&lock_path, "").unwrap();
        let deadline = Instant::now() + Duration::from_millis(500);
        let lease = acquire_lock(&lock_path, deadline).unwrap();
        let cwd = File::open(&root).unwrap();
        let mut command = Command::new(env::current_exe().unwrap());
        command.args(["--exact", "tests::deadline_kills_and_reaps_descendants_before_lease_release"])
            .env("JJ_PROXY_DEADLINE_CHILD", "leader").env("JJ_PROXY_DEADLINE_ROOT", &root);
        unsafe { command.pre_exec(limits_and_cwd(cwd.as_raw_fd())); }
        let (status, _, _) = run_bounded(&mut command, deadline).unwrap();
        assert_eq!(124, status);
        for role in ["leader", "descendant"] {
            let pid: i32 = fs::read_to_string(root.join(format!("{role}.pid"))).unwrap().parse().unwrap();
            assert_eq!(Err(nix::errno::Errno::ESRCH), kill(Pid::from_raw(pid), None), "{role} survived or was not reaped");
        }
        drop(lease);
        let _next = acquire_lock(&lock_path, Instant::now() + Duration::from_secs(1)).unwrap();
        fs::remove_dir_all(root).unwrap();
    }


    #[test]
    fn startup_budget_is_positive_and_shared_between_lock_acquisitions() {
        assert_eq!(TIMEOUT, startup_timeout(None).unwrap());
        assert_eq!(Duration::from_secs(120), startup_timeout(Some("120")).unwrap());
        for value in ["", "0", "-1", "+1", " 120", "1.5", "18446744073709551616"] {
            assert!(startup_timeout(Some(value)).is_err(), "accepted {value:?}");
        }
        let root = env::temp_dir().join(format!("jj-startup-budget-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        let first = root.join("first.lock"); let second = root.join("second.lock");
        fs::write(&first, "").unwrap(); fs::write(&second, "").unwrap();
        let held = acquire_lock(&second, Instant::now() + Duration::from_secs(1)).unwrap();
        let deadline = Instant::now() + Duration::from_millis(80);
        let first_lease = acquire_lock(&first, deadline).unwrap();
        // Model configuration preparation consuming the entire shared budget.
        while Instant::now() < deadline { thread::sleep(Duration::from_millis(5)); }
        drop(first_lease);
        let started = Instant::now();
        assert!(acquire_lock(&second, deadline).is_err());
        assert!(started.elapsed() < Duration::from_millis(40));
        drop(held); fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn cancellation_racing_with_lock_admission_releases_the_lease() {
        let root = env::temp_dir().join(format!("jj-lock-admission-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        let lock_path = root.join("request.lock"); fs::write(&lock_path, "").unwrap();
        let mut checks = 0;
        let result = acquire_lock_checked(&lock_path, Instant::now() + Duration::from_secs(1), || {
            checks += 1;
            if checks == 2 { bail!("request canceled after acquiring ownership"); }
            Ok(())
        });
        assert!(result.is_err()); assert_eq!(2, checks);
        let _next = acquire_lock(&lock_path, Instant::now() + Duration::from_secs(1)).unwrap();
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn disconnected_queued_request_cannot_mutate_but_write_half_close_can() {
        use std::sync::mpsc;
        let Some(jj) = real_jj() else { eprintln!("SKIP queued disconnect: no real JJ"); return; };
        let root = env::temp_dir().join(format!("jj-peer-cancel-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        let root = fs::canonicalize(root).unwrap();
        let repo = root.join("repository");
        native(&jj, &root, &["git", "init", repo.to_str().unwrap()]);
        let authority = test_authority(&root, "repository");
        fs::write(&authority.lock, "").unwrap();
        fs::write(root.join("trusted.toml"), include_str!("../jj.toml")).unwrap();
        fs::create_dir(root.join("config")).unwrap();
        for disconnect in [false, true] {
            let filename = if disconnect { "canceled-file" } else { "normal-file" };
            fs::write(repo.join(filename), "selected contents").unwrap();
            let before = native(&jj, &root, &["-R", repo.to_str().unwrap(), "--ignore-working-copy", "op", "log", "--no-graph", "-T", "id"]);
            let lease = acquire_lock(Path::new(&authority.lock), Instant::now() + Duration::from_secs(1)).unwrap();
            let (mut client, mut server) = UnixStream::pair().unwrap();
            let request = Request { version: PROTOCOL_VERSION, mode: RequestMode::Mutate, cwd: repo.to_str().unwrap().into(),
                argv: vec!["commit".into(), format!("root:{filename}"), "-m".into(), filename.into()],
                agent_split: None, user: Some("Agent cancellation".into()), email: Some("cancel@example.test".into()) };
            write_frame(&mut client, &serde_json::to_vec(&request).unwrap()).unwrap();
            client.shutdown(Shutdown::Write).unwrap();
            let (decoded_tx, decoded_rx) = mpsc::channel();
            let (done_tx, done_rx) = mpsc::channel();
            let worker_root = root.clone(); let worker_jj = jj.clone(); let worker_authority = authority.clone();
            let worker = thread::spawn(move || {
                let request: Request = serde_json::from_slice(&read_frame(&mut server, MAX_REQUEST).unwrap()).unwrap();
                require_eof(&mut server).unwrap();
                let source = File::open(&worker_root).unwrap();
                let config = worker_root.join("trusted.toml"); let config_home = worker_root.join("config");
                let runtime = Runtime { source: &worker_root, work: None, mounts: &[], jj: &worker_jj, config: &config, config_home: &config_home, push: None, after_author_update: None };
                let policy = policy::Policy::load(Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/policy.toml"))).unwrap();
                // The complete half-closed request is decoded while another
                // owner holds the target lock. No JJ mutation can yet be admitted.
                decoded_tx.send(()).unwrap();
                let response = execute_with_runtime(&request, &policy, source.as_raw_fd(), &[worker_authority],
                    worker_root.to_str().unwrap(), &runtime, Instant::now() + Duration::from_secs(5), Some(&server));
                done_tx.send(response).unwrap();
            });
            decoded_rx.recv_timeout(Duration::from_secs(1)).unwrap();
            if disconnect {
                drop(client);
                // Cancellation must finish while ownership is STILL unavailable,
                // not run an orphan prehook after the previous owner releases it.
                let response = done_rx.recv_timeout(Duration::from_secs(1)).expect("disconnected waiter did not cancel while blocked");
                assert_ne!(0, response.exit); assert!(response.stderr.contains("request canceled"), "{}", response.stderr);
                assert_eq!(before, native(&jj, &root, &["-R", repo.to_str().unwrap(), "--ignore-working-copy", "op", "log", "--no-graph", "-T", "id"]));
                drop(lease); worker.join().unwrap();
                assert_eq!(before, native(&jj, &root, &["-R", repo.to_str().unwrap(), "--ignore-working-copy", "op", "log", "--no-graph", "-T", "id"]));
            } else {
                assert!(matches!(done_rx.recv_timeout(Duration::from_millis(80)), Err(mpsc::RecvTimeoutError::Timeout)), "write half-close canceled a valid waiter");
                drop(lease);
                let response = done_rx.recv_timeout(Duration::from_secs(3)).unwrap();
                assert_eq!(0, response.exit, "{}", response.stderr);
                worker.join().unwrap(); drop(client);
                assert_ne!(before, native(&jj, &root, &["-R", repo.to_str().unwrap(), "--ignore-working-copy", "op", "log", "--no-graph", "-T", "id"]));
            }
        }
        // A disconnect after the actual prehook has started the operation is
        // outcome-unknown to the client, not permission to interrupt its sequence.
        fs::write(repo.join("started-file"), "started contents").unwrap();
        let (client, server) = UnixStream::pair().unwrap();
        client.shutdown(Shutdown::Write).unwrap();
        let client = std::cell::RefCell::new(Some(client));
        let disconnect_after_hook = || { drop(client.borrow_mut().take()); };
        let source = File::open(&root).unwrap();
        let config = root.join("trusted.toml"); let config_home = root.join("config");
        let runtime = Runtime { source: &root, work: None, mounts: &[], jj: &jj, config: &config, config_home: &config_home,
            push: None, after_author_update: Some(&disconnect_after_hook) };
        let policy = policy::Policy::load(Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/policy.toml"))).unwrap();
        let started = Request { version: PROTOCOL_VERSION, mode: RequestMode::Mutate, cwd: repo.to_str().unwrap().into(),
            argv: ["commit", "root:started-file", "-m", "started request"].into_iter().map(str::to_owned).collect(),
            agent_split: None, user: Some("Agent started".into()), email: Some("started@example.test".into()) };
        let response = execute_with_runtime(&started, &policy, source.as_raw_fd(), &[authority], root.to_str().unwrap(),
            &runtime, Instant::now() + Duration::from_secs(5), Some(&server));
        assert_eq!(0, response.exit, "started operation was canceled: {}", response.stderr);
        assert_eq!("Agent started", native(&jj, &root, &["-R", repo.to_str().unwrap(), "log", "--no-graph", "-r", "description(substring:\"started request\")", "-T", "author.name()"]));
        let trusted_config: toml::Value = toml::from_str(include_str!("../jj.toml")).unwrap();
        assert_eq!(trusted_config["user"]["name"].as_str().unwrap(), native(&jj, &root, &["-R", repo.to_str().unwrap(), "log", "--no-graph", "-r", "@", "-T", "author.name()"]), "started disconnect skipped author reset");
        fs::remove_dir_all(root).unwrap();
    }

}
