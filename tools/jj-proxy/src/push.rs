//! The launcher grants a single remote of the active checkout. JJ still
//! selects commits and records push results. Its Git subprocess may publish
//! only the checked updates to explicitly selected branches.
use crate::workspaces::Workspace;
use color_eyre::eyre::{bail, eyre, Result, WrapErr};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};
use std::os::unix::{
    ffi::{OsStrExt, OsStringExt},
    fs::MetadataExt,
};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::{
    ffi::{CString, OsString},
    fs, io,
};

#[cfg(test)]
#[path = "push_tests.rs"]
mod tests;

pub const GIT_CONTEXT: &str = "JJ_PROXY_INTERNAL_PUSH_GIT";
pub const CREDENTIAL_PATH: &str = "JJ_PROXY_INTERNAL_PUSH_CREDENTIAL_PATH";
pub const TOKEN: &str = "/run/secrets/jj-push-token";
const GIT: &str = "/trusted/bin/git";
const GITHUB: &str = "https://github.com/";
const USAGE: &str =
    "expected jj git push --remote NAME with explicit --named BRANCH=REV or --bookmark BRANCH selections";

#[derive(Deserialize, Serialize)]
#[serde(untagged)]
enum BranchPrefixes {
    One(String),
    Many(Vec<String>),
}

impl BranchPrefixes {
    fn as_slice(&self) -> &[String] {
        match self {
            Self::One(prefix) => std::slice::from_ref(prefix),
            Self::Many(prefixes) => prefixes,
        }
    }
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Grant {
    remote: String,
    url: String,
    branch_prefix: BranchPrefixes,
}

impl Grant {
    pub fn parse(json: &str) -> Result<Self> {
        let grant: Self = serde_json::from_str(json).wrap_err("invalid JJ_PROXY_PUSH")?;
        let start = |s: &str| s.as_bytes().first().is_some_and(u8::is_ascii_alphanumeric);
        if !start(&grant.remote) || !grant.remote.bytes().all(name_byte) {
            bail!("invalid push remote name");
        }
        github_path(&grant.url)?;
        let prefixes = grant.branch_prefix.as_slice();
        if prefixes.is_empty()
            || prefixes
                .iter()
                .any(|prefix| !prefix.ends_with('/') || prefix.contains('\0'))
        {
            bail!("invalid push branch prefix; expected one or more Git branch namespaces ending in '/'");
        }
        Ok(grant)
    }

    pub fn verify_namespace(&self) -> Result<()> {
        self.check_namespace(&Git::trusted())
    }

    fn check_namespace(&self, git: &Git<'_>) -> Result<()> {
        for prefix in self.branch_prefix.as_slice() {
            let output = git
                .command()
                .args(["check-ref-format", &format!("refs/heads/{prefix}probe")])
                .output()?;
            if !output.status.success() {
                bail!("invalid push branch namespace {prefix:?}");
            }
        }
        Ok(())
    }

    pub fn prepare<'a>(
        &'a self,
        options: &'a [String],
        authority: &Workspace,
    ) -> Result<Context<'a>> {
        let (remote, selections) = push_arguments(options)?;
        if remote != self.remote {
            bail!("push is only allowed to remote {:?}", self.remote);
        }
        let mut references = BTreeSet::new();
        let prefixes = self.branch_prefix.as_slice();
        for selection in &selections {
            let branch = selection.branch()?;
            if branch.contains('\0')
                || branch.len() > 65_536
                || !prefixes.iter().any(|prefix| {
                    branch
                        .strip_prefix(prefix)
                        .is_some_and(|suffix| !suffix.is_empty())
                })
            {
                bail!("push branch must be a Git branch under one of {prefixes:?}");
            }
            references.insert(format!("refs/heads/{branch}"));
        }
        Ok(Context {
            grant: self,
            selections,
            references,
            git_dir: PathBuf::from(&authority.git_dir),
            common_dir: PathBuf::from(&authority.common_dir),
        })
    }
}

fn name_byte(b: u8) -> bool {
    b.is_ascii_alphanumeric() || matches!(b, b'.' | b'-' | b'_')
}

/// Return the exact path Git's credential protocol sends, omitting one trailing slash.
fn github_path(url: &str) -> Result<&str> {
    let path = url
        .strip_prefix(GITHUB)
        .ok_or_else(|| eyre!("push URL must use https://github.com/"))?;
    let path = path.strip_suffix('/').unwrap_or(path);
    let (owner, repo) = path
        .split_once('/')
        .ok_or_else(|| eyre!("push URL must name one GitHub repository"))?;
    let repo = repo.strip_suffix(".git").unwrap_or(repo);
    if !owner
        .as_bytes()
        .first()
        .is_some_and(u8::is_ascii_alphanumeric)
        || !owner
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-')
        || matches!(repo, "" | "." | "..")
        || !repo.bytes().all(name_byte)
    {
        bail!("push URL must name one GitHub repository without URL options");
    }
    Ok(path)
}

#[derive(Clone, Copy)]
enum Selection<'a> {
    Named(&'a str),
    Bookmark(&'a str),
}

impl<'a> Selection<'a> {
    /// Resolve only the destination name; JJ owns revision resolution.
    fn branch(&self) -> Result<&'a str> {
        match *self {
            Self::Named(named) => {
                let (branch, rev) = named.split_once('=').ok_or_else(|| eyre!(USAGE))?;
                if rev.is_empty() || rev.contains('\0') || rev.len() > 65_536 {
                    bail!("invalid push revision");
                }
                Ok(branch)
            }
            Self::Bookmark(branch) => Ok(branch),
        }
    }

    /// Preserve literal bookmark selection rather than enabling JJ's glob syntax.
    fn jj_arg(&self) -> String {
        match self {
            Self::Named(named) => format!("--named={named}"),
            Self::Bookmark(branch) => format!("--bookmark=exact:{branch}"),
        }
    }
}

/// Restrict caller selections to explicit branch names and one remote.
fn push_arguments(argv: &[String]) -> Result<(&str, Vec<Selection<'_>>)> {
    let mut args = argv.iter();
    let mut remote = None;
    let mut selections = Vec::new();
    while let Some(arg) = args.next() {
        let (option, value) = match arg.split_once('=') {
            Some(pair) => pair,
            None => (
                arg.as_str(),
                args.next().ok_or_else(|| eyre!(USAGE))?.as_str(),
            ),
        };
        if value.is_empty() {
            bail!(USAGE);
        }
        match option {
            "--remote" if remote.is_none() => remote = Some(value),
            "--named" => selections.push(Selection::Named(value)),
            "--bookmark" => selections.push(Selection::Bookmark(value)),
            _ => {
                bail!(USAGE);
            }
        }
    }
    if selections.is_empty() {
        bail!(USAGE);
    }
    Ok((remote.ok_or_else(|| eyre!(USAGE))?, selections))
}

pub struct Context<'a> {
    grant: &'a Grant,
    selections: Vec<Selection<'a>>,
    references: BTreeSet<String>,
    git_dir: PathBuf,
    common_dir: PathBuf,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct GitContext {
    references: BTreeSet<String>,
    remote: String,
    url: String,
    git_dir: PathBuf,
    common_dir: PathBuf,
}

impl Context<'_> {
    pub fn configure(&self, command: &mut Command, executable: &Path) -> Result<()> {
        // JJ validates the revset, checks the commit, and imports the result.
        // Only its pinned, checked Git subprocess can use the push credential.
        let executable = executable
            .to_str()
            .ok_or_else(|| eyre!("invalid trusted Git wrapper path"))?;
        command.args([
            "--config",
            &format!("git.executable-path={}", serde_json::to_string(executable)?),
        ]);
        command
            .args(["git", "push", "--remote", &self.grant.remote])
            .args(self.selections.iter().map(Selection::jj_arg));
        command.env(
            GIT_CONTEXT,
            serde_json::to_string(&GitContext {
                references: self.references.clone(),
                remote: self.grant.remote.clone(),
                url: self.grant.url.clone(),
                git_dir: self.git_dir.clone(),
                common_dir: self.common_dir.clone(),
            })?,
        );
        Ok(())
    }
}

/// One validated refspec and its exact lease, as produced by JJ.
#[derive(Debug)]
struct Update<'a> {
    reference: &'a str,
    before: Option<&'a str>,
    after: &'a str,
    lease: &'a str,
    refspec: &'a str,
}

fn oid(value: &str) -> bool {
    value.len() == 40
        && value
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        && value.bytes().any(|b| b != b'0')
}

impl GitContext {
    /// Recognize the pinned JJ Git subprocess protocol. JJ may omit unchanged
    /// bookmarks, but each transmitted refspec needs its own exact lease.
    fn updates<'a>(&self, argv: &'a [String]) -> Result<Vec<Update<'a>>> {
        let [c1, fsmonitor, c2, submodule, git_dir, path, push, porcelain, no_verify, rest @ ..] =
            argv
        else {
            bail!("unexpected Git invocation from Jujutsu");
        };
        if [
            c1.as_str(),
            fsmonitor,
            c2,
            submodule,
            git_dir,
            push,
            porcelain,
            no_verify,
        ] != [
            "-c",
            "core.fsmonitor=false",
            "-c",
            "submodule.recurse=false",
            "--git-dir",
            "push",
            "--porcelain",
            "--no-verify",
        ] {
            bail!("unexpected Git invocation from Jujutsu");
        }
        let actual = fs::metadata(path).wrap_err("cannot verify Jujutsu's push repository")?;
        let expected =
            fs::metadata(&self.git_dir).wrap_err("cannot verify the startup push repository")?;
        if (actual.dev(), actual.ino()) != (expected.dev(), expected.ino()) {
            bail!("Jujutsu selected a different Git repository for push");
        }
        let rest = if rest.first().is_some_and(|arg| arg == "--progress") {
            &rest[1..]
        } else {
            rest
        };
        let end = rest
            .iter()
            .position(|arg| arg == "--")
            .ok_or_else(|| eyre!("expected checked Git branch updates"))?;
        let [_, remote, refspecs @ ..] = &rest[end..] else {
            bail!("expected Git push remote and refspecs");
        };
        if remote != &self.remote {
            bail!("unexpected Git push remote");
        }
        if refspecs.is_empty() || end != refspecs.len() {
            bail!("expected one exact Git push lease per branch update");
        }
        let mut leases = BTreeMap::new();
        for lease in &rest[..end] {
            let (reference, before) = lease
                .strip_prefix("--force-with-lease=")
                .and_then(|lease| lease.split_once(':'))
                .ok_or_else(|| eyre!("Jujutsu did not supply a checked Git push lease"))?;
            if !self.references.contains(reference) || (!before.is_empty() && !oid(before)) {
                bail!("Git push did not select an approved branch and exact commit IDs");
            }
            if leases.insert(reference, (lease.as_str(), before)).is_some() {
                bail!("duplicate Git push lease for {reference:?}");
            }
        }
        refspecs
            .iter()
            .map(|refspec| {
                let (after, reference) = refspec
                    .split_once(':')
                    .ok_or_else(|| eyre!("invalid Git push refspec"))?;
                if after.is_empty() {
                    bail!("Git push cannot delete branches");
                }
                if !oid(after) {
                    bail!("Git push requires an exact new commit ID");
                }
                let (lease, before) = leases
                    .remove(reference)
                    .ok_or_else(|| eyre!("Git push ref {reference:?} has no matching lease"))?;
                Ok(Update {
                    reference,
                    before: (!before.is_empty()).then_some(before),
                    after,
                    lease,
                    refspec,
                })
            })
            .collect()
    }

    fn verify_remote(&self, git: &Git<'_>) -> Result<()> {
        let expected = format!("{}\n", self.url);
        for flags in [&["--all"][..], &["--push", "--all"][..]] {
            let output = git
                .command()
                .arg("--git-dir")
                .arg(&self.git_dir)
                .args(["remote", "get-url"])
                .args(flags)
                .arg("--")
                .arg(&self.remote)
                .output()?;
            if !output.status.success() || output.stdout != expected.as_bytes() {
                bail!(
                    "remote {:?} must have exactly the approved fetch and push URL {:?}",
                    self.remote,
                    self.url
                );
            }
        }
        Ok(())
    }

    /// Validate the entire batch before making one isolated Git push.
    fn publish(
        &self,
        updates: Vec<Update<'_>>,
        git: &Git<'_>,
        temporary: &Path,
        configure_transport: impl FnOnce(&mut Command),
    ) -> Result<i32> {
        self.verify_remote(git)?;
        let dir = Scratch::create(temporary)?;
        let checked = |command: &mut Command, reason: &str| -> Result<()> {
            let output = command.output()?;
            if !output.status.success() {
                bail!(
                    "{reason}: {}",
                    String::from_utf8_lossy(&output.stderr).trim()
                );
            }
            Ok(())
        };
        checked(
            git.command().current_dir(&dir.0).args([
                "init",
                "--bare",
                "--template=",
                "--object-format=sha1",
            ]),
            "could not initialize isolated Git push directory",
        )?;
        // Borrow the checkout's objects without inheriting its config, hooks,
        // replacement refs, or shallow-history settings.
        let objects = self.common_dir.join("objects");
        let objects = objects
            .to_str()
            .filter(|s| !s.contains('\n'))
            .ok_or_else(|| eyre!("invalid Git objects path"))?;
        fs::write(
            dir.0.join("objects/info/alternates"),
            format!("{objects}\n"),
        )?;
        let git = || {
            let mut command = git.command();
            command.current_dir(&dir.0);
            command
        };
        let mut checked_commits = BTreeSet::new();
        for update in &updates {
            checked(
                git().args(["check-ref-format", update.reference]),
                "invalid Git branch ref",
            )?;
            for id in std::iter::once(update.after).chain(update.before) {
                if checked_commits.insert(id) {
                    let output = git().args(["cat-file", "-t", id]).output()?;
                    if !output.status.success() || output.stdout != b"commit\n" {
                        bail!("Git push requires an available commit: {id}");
                    }
                }
            }
        }

        // Retain every lease byte for byte and let Git decide each update.
        let mut command = git();
        configure_transport(&mut command);
        command
            .args(["push", "--porcelain", "--no-verify", "--no-follow-tags"])
            .args(updates.iter().map(|update| update.lease))
            .args(["--", &self.url])
            .args(updates.iter().map(|update| update.refspec));
        // Keep Git's porcelain stdout and stderr intact for JJ's push parser.
        Ok(command.status()?.code().unwrap_or(128))
    }
}

struct Scratch(PathBuf);
impl Scratch {
    fn create(parent: &Path) -> Result<Self> {
        let prefix = parent.join("git-push.XXXXXX");
        let mut template = CString::new(prefix.as_os_str().as_bytes())?.into_bytes_with_nul();
        // SAFETY: mkdtemp rewrites only the six trailing template bytes of the
        // initialized, writable, NUL-terminated buffer and creates mode 0700.
        if unsafe { nix::libc::mkdtemp(template.as_mut_ptr().cast()) }.is_null() {
            return Err(io::Error::last_os_error())
                .wrap_err("could not create isolated Git directory");
        }
        template.pop();
        Ok(Self(OsString::from_vec(template).into()))
    }
}
impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

struct Git<'a> {
    executable: &'a Path,
    path: &'a str,
}
impl Git<'_> {
    fn trusted() -> Git<'static> {
        Git {
            executable: Path::new(GIT),
            path: "/trusted/bin",
        }
    }

    fn command(&self) -> Command {
        let mut command = Command::new(self.executable);
        command
            .env_clear()
            .envs([
                ("PATH", self.path),
                ("HOME", "/nonexistent"),
                ("GIT_CONFIG_NOSYSTEM", "1"),
                ("GIT_CONFIG_GLOBAL", "/dev/null"),
                ("GIT_TERMINAL_PROMPT", "0"),
                ("GIT_NO_REPLACE_OBJECTS", "1"),
                ("LC_ALL", "C"),
            ])
            .stdin(Stdio::null());
        command
    }
}

pub fn git_subprocess(context: &str, argv: &[String], temporary: &Path) -> Result<i32> {
    let context: GitContext =
        serde_json::from_str(context).wrap_err("invalid trusted Git push context")?;
    let path = github_path(&context.url)?;
    let updates = context.updates(argv)?;
    context.publish(updates, &Git::trusted(), temporary, |command| {
        command.env(CREDENTIAL_PATH, path);
        command.args([
            "-c",
            "protocol.allow=never",
            "-c",
            "protocol.https.allow=always",
            "-c",
            "http.followRedirects=false",
            "-c",
            "credential.useHttpPath=true",
            "-c",
            "credential.helper=!/trusted/bin/jj-proxy github-push-credential",
        ]);
    })
}
