use super::*;
use std::{
    env,
    os::{fd::FromRawFd, unix::fs::PermissionsExt},
    process::Output,
};

const URL: &str = "https://github.com/acme/demo.git";
const BRANCH: &str = "dev+preview/topic";
const REF: &str = "refs/heads/dev+preview/topic";
const SIBLING_REF: &str = "refs/heads/dev+preview/sibling";

fn test_git() -> Git<'static> {
    Git {
        executable: Path::new("/usr/bin/git"),
        path: "/usr/bin:/bin",
    }
}

fn fixture_grant(url: &str, prefix: &str) -> Result<Grant> {
    Grant::parse(
        &serde_json::json!({"remote": "origin", "url": url, "branch_prefix": prefix}).to_string(),
    )
}

fn authority(root: &Path) -> Workspace {
    let path = |name| root.join(name).to_str().unwrap().to_owned();
    Workspace {
        root: root.to_str().unwrap().into(),
        git_dir: path(".git"),
        common_dir: path(".git"),
        jj_repo: path(".jj/repo"),
        lock: path("request.lock"),
    }
}

fn args<const N: usize>(args: [&str; N]) -> Vec<String> {
    args.map(str::to_owned).into()
}

#[test]
fn exact_github_url_and_explicit_in_prefix_branches_are_required() {
    for (url, path) in [
        ("https://github.com/acme/demo", "acme/demo"),
        (URL, "acme/demo.git"),
        ("https://github.com/acme/demo/", "acme/demo"),
        ("https://github.com/acme/demo.git/", "acme/demo.git"),
    ] {
        let grant = fixture_grant(url, "dev+preview/").unwrap();
        grant.check_namespace(&test_git()).unwrap();
        assert_eq!(grant.url, url);
        assert_eq!(github_path(&grant.url).unwrap(), path);
    }
    for url in [
        "https://github.com.evil/acme/demo",
        "https://github.com@evil/acme/demo",
        "http://github.com/acme/demo",
        "https://github.com:443/acme/demo",
        "https://github.com/acme/demo.git//",
        "https://github.com/acme/demo.git/extra",
        "https://github.com/acme/demo.git/?param",
        "https://github.com/acme/demo.git?param",
        "https://github.com/acme/demo#frag",
        "https://github.com/acme%2Fteam/demo",
        "https://github.com/acme/..",
    ] {
        assert!(fixture_grant(url, "dev/").is_err(), "accepted {url}");
    }
    for prefix in ["/", "dev//", "dev/.hidden/", "dev/wild*/"] {
        assert!(
            fixture_grant(URL, prefix)
                .unwrap()
                .check_namespace(&test_git())
                .is_err(),
            "accepted {prefix}"
        );
    }
    let grant = fixture_grant(URL, "dev+preview/").unwrap();
    let authority = authority(Path::new("/no-repo-needed"));
    for (invocation, expected) in [
        (
            args(["--remote", "origin", "--named", "dev+preview/topic=@-"]),
            vec![REF],
        ),
        (
            args(["--bookmark=dev+preview/topic", "--remote=origin"]),
            vec![REF],
        ),
        (
            args([
                "--remote=origin",
                "--bookmark=dev+preview/topic",
                "--named",
                "dev+preview/sibling=@-",
            ]),
            vec![REF, SIBLING_REF],
        ),
    ] {
        let context = grant.prepare(&invocation, &authority).unwrap();
        assert_eq!(
            context.references,
            expected.into_iter().map(str::to_owned).collect()
        );
    }
    for invocation in [
        args(["--remote", "fork", "--bookmark", BRANCH]),
        args(["--bookmark", BRANCH]),
        args([
            "--remote",
            "origin",
            "--bookmark",
            "dev+preview-similar/topic",
        ]),
        args([
            "--remote",
            "origin",
            "--bookmark",
            "exact:dev+preview/topic",
        ]),
        args([
            "--remote",
            "origin",
            "--bookmark",
            BRANCH,
            "--remote=origin",
        ]),
        args([
            "--remote",
            "origin",
            "--bookmark",
            BRANCH,
            "--named",
            "outside/other=@-",
        ]),
        args(["--remote", "origin", "--bookmark", BRANCH, "--at-op=@-"]),
        args([
            "--remote",
            "origin",
            "--bookmark",
            BRANCH,
            "--allow-empty-description",
        ]),
        args(["--remote", "origin", "--all"]),
        args(["--remote", "origin", "--deleted"]),
        args(["--remote", "origin", "--tag", BRANCH]),
        args(["--remote", "origin", "--named", "dev+preview/topic="]),
        args(["--remote", "origin", "--bookmark"]),
        args(["--remote", "origin"]),
        args(["--remote", "origin", "--bookmark", BRANCH, "--dry-run"]),
        args([
            "--remote",
            "origin",
            "--bookmark",
            BRANCH,
            "--option=ci.skip",
        ]),
    ] {
        assert!(
            grant.prepare(&invocation, &authority).is_err(),
            "accepted {invocation:?}"
        );
    }
}

#[test]
fn a_push_batch_can_select_branches_from_multiple_namespaces() {
    let grant = Grant::parse(
        r#"{"remote":"origin","url":"https://github.com/acme/demo.git","branch_prefix":["dev+preview/","team/work/"]}"#,
    )
    .unwrap();
    grant.check_namespace(&test_git()).unwrap();
    let authority = authority(Path::new("/no-repo-needed"));
    let invocation = args([
        "--remote=origin",
        "--bookmark=dev+preview/topic",
        "--named=team/work/fix=@-",
    ]);
    let context = grant.prepare(&invocation, &authority).unwrap();
    assert_eq!(
        context.references,
        [REF.into(), "refs/heads/team/work/fix".into()].into()
    );

    for outside in ["team/work", "team/work-alike/fix", "unrelated/fix"] {
        let mut mixed = invocation.clone();
        mixed.push(format!("--bookmark={outside}"));
        assert!(
            grant.prepare(&mixed, &authority).is_err(),
            "accepted {outside}"
        );
    }
}

#[test]
fn any_invalid_namespace_invalidates_the_grant() {
    for value in [
        "[]",
        r#"["dev/", 2]"#,
        r#"["dev/", ""]"#,
        r#"["dev/", "missing-slash"]"#,
        r#"["dev/", "bad\u0000/"]"#,
    ] {
        let grant = format!(r#"{{"remote":"origin","url":"{URL}","branch_prefix":{value}}}"#);
        assert!(Grant::parse(&grant).is_err(), "accepted {value}");
    }
    let grant = Grant::parse(r#"{"remote":"origin","url":"https://github.com/acme/demo.git","branch_prefix":["dev/","team//"]}"#)
        .unwrap();
    assert!(grant.check_namespace(&test_git()).is_err());
}

#[test]
fn git_batch_must_pair_each_update_with_its_own_exact_lease() {
    let scratch = Scratch::create(&env::temp_dir()).unwrap();
    let context = GitContext {
        references: [REF.into(), SIBLING_REF.into()].into(),
        remote: "origin".into(),
        url: URL.into(),
        git_dir: scratch.0.clone(),
        common_dir: scratch.0.clone(),
    };
    let after = "ab12345678901234567890123456789012345678";
    let before = "cd12345678901234567890123456789012345678";
    let lease = format!("--force-with-lease={REF}:{before}");
    let refspec = format!("{after}:{REF}");
    let invocation = args([
        "-c",
        "core.fsmonitor=false",
        "-c",
        "submodule.recurse=false",
        "--git-dir",
        scratch.0.to_str().unwrap(),
        "push",
        "--porcelain",
        "--no-verify",
        &lease,
        "--",
        "origin",
        &refspec,
    ]);
    let [update] = context.updates(&invocation).unwrap().try_into().unwrap();
    assert_eq!(update.after, after);
    assert_eq!(update.before, Some(before));
    for (index, replacement) in [
        (7, "--force".to_owned()),
        (9, format!("--force-with-lease={REF}")),
        (
            9,
            format!("--force-with-lease=refs/heads/dev+preview/sibling:{before}"),
        ),
        (11, URL.to_owned()),
        (12, format!(":{REF}")),
        (12, format!("+{after}:{REF}")),
        (12, format!("{after}:refs/tags/dev+preview/topic")),
        (12, format!("{after}:refs/heads/dev+preview/sibling")),
        (12, format!("HEAD:{REF}")),
    ] {
        let mut bad = invocation.clone();
        bad[index] = replacement;
        assert!(context.updates(&bad).is_err(), "accepted {bad:?}");
    }
    let sibling_lease = format!("--force-with-lease={SIBLING_REF}:");
    let sibling_refspec = format!("{before}:{SIBLING_REF}");
    let outside = "refs/heads/outside";
    let outside_lease = format!("--force-with-lease={outside}:{before}");
    let outside_refspec = format!("{after}:{outside}");
    let batch = |tail: &[&str]| {
        invocation[..9]
            .iter()
            .cloned()
            .chain(tail.iter().map(|arg| (*arg).to_owned()))
            .collect::<Vec<_>>()
    };
    // Lease and refspec order need not match. Creation uses an empty lease.
    let reversed = batch(&[
        "--progress",
        &sibling_lease,
        &lease,
        "--",
        "origin",
        &refspec,
        &sibling_refspec,
    ]);
    let updates = context.updates(&reversed).unwrap();
    let by_ref = updates
        .iter()
        .map(|update| {
            (
                update.reference,
                (update.before, update.after, update.lease, update.refspec),
            )
        })
        .collect::<BTreeMap<_, _>>();
    assert_eq!(updates.len(), 2);
    assert_eq!(
        by_ref[REF],
        (Some(before), after, lease.as_str(), refspec.as_str())
    );
    assert_eq!(
        by_ref[SIBLING_REF],
        (
            None,
            before,
            sibling_lease.as_str(),
            sibling_refspec.as_str()
        )
    );

    for (reason, tail) in [
        ("empty batch", &["--", "origin"][..]),
        ("missing leases", &["--", "origin", &refspec]),
        ("missing refspecs", &[&lease, "--", "origin"]),
        (
            "extra lease",
            &[&lease, &sibling_lease, "--", "origin", &refspec],
        ),
        (
            "extra refspec",
            &[&lease, "--", "origin", &refspec, &sibling_refspec],
        ),
        (
            "unpaired equal counts",
            &[&sibling_lease, "--", "origin", &refspec],
        ),
        (
            "duplicate lease",
            &[&lease, &lease, "--", "origin", &refspec, &sibling_refspec],
        ),
        (
            "duplicate refspec",
            &[&lease, &sibling_lease, "--", "origin", &refspec, &refspec],
        ),
        (
            "outside pair",
            &[
                &lease,
                &outside_lease,
                "--",
                "origin",
                &refspec,
                &outside_refspec,
            ],
        ),
        (
            "unapproved atomic flag",
            &["--atomic", &lease, "--", "origin", &refspec],
        ),
        (
            "unexpected second progress flag",
            &["--progress", "--progress", &lease, "--", "origin", &refspec],
        ),
    ] {
        let bad = batch(tail);
        assert!(context.updates(&bad).is_err(), "accepted {reason}: {bad:?}");
    }
}

fn ok(output: Output) -> String {
    assert!(
        output.status.success(),
        "{}\n{}",
        String::from_utf8_lossy(&output.stdout),
        String::from_utf8_lossy(&output.stderr)
    );
    String::from_utf8(output.stdout).unwrap().trim().to_owned()
}

#[test]
fn local_transport_child() {
    let Some(arguments_file) = env::var_os("JJ_PROXY_TEST_GIT_ARGS") else {
        return;
    };
    let run = || -> Result<i32> {
        let argv = nul_args(&fs::read_to_string(arguments_file)?);
        let context: GitContext = serde_json::from_str(&env::var(GIT_CONTEXT)?)?;
        let updates = context.updates(&argv)?;
        let local = env::var("JJ_PROXY_TEST_LOCAL_REMOTE")?;
        let scratch = env::var("JJ_PROXY_TEST_SCRATCH")?;
        let porcelain_fd = nix::unistd::dup(3)?;
        // SAFETY: dup returned a new descriptor owned by this test process.
        let porcelain = unsafe { fs::File::from_raw_fd(porcelain_fd) };
        context.publish(updates, &test_git(), Path::new(&scratch), |command| {
            command
                .args([
                    "-c",
                    "protocol.allow=never",
                    "-c",
                    "protocol.file.allow=always",
                    "-c",
                    &format!("url.file://{local}.insteadOf={}", context.url),
                ])
                .stdout(porcelain);
        })
    };
    match run() {
        Ok(status) => std::process::exit(status),
        Err(error) => {
            eprintln!("error: {error:#}");
            std::process::exit(2);
        }
    }
}

/// Real JJ and Git against a private local repository with only the final transport replaced.
struct PushFixture {
    root: Scratch,
    jj: PathBuf,
    checkout: PathBuf,
    remote: PathBuf,
    grant: Grant,
}

impl PushFixture {
    /// Initialize an isolated colocated workspace and bare remote.
    fn init(grant: Grant) -> Option<Self> {
        grant.check_namespace(&test_git()).unwrap();
        let Some(jj) = crate::tests::real_jj() else {
            eprintln!("SKIP push workflow: no real JJ");
            return None;
        };
        let mut root = Scratch::create(&env::temp_dir()).unwrap();
        root.0 = fs::canonicalize(&root.0).unwrap();
        let checkout = root.0.join("checkout");
        let remote = root.0.join("remote.git");
        let fixture = Self {
            root,
            jj,
            checkout,
            remote,
            grant,
        };
        fs::write(fixture.root.0.join("jj.toml"), include_str!("../jj.toml")).unwrap();
        ok(fixture
            .native(&fixture.root.0)
            .args(["git", "init", "--colocate"])
            .arg(&fixture.checkout)
            .output()
            .unwrap());
        ok(fixture.git_at(
            &fixture.root.0,
            &["init", "--bare", fixture.remote.to_str().unwrap()],
        ));
        ok(fixture.git_at(&fixture.checkout, &["remote", "add", "origin", URL]));
        let wrapper = fixture.root.0.join("push-git");
        fs::write(
            &wrapper,
            include_str!("../tests/fixtures/push-transport.sh"),
        )
        .unwrap();
        fs::set_permissions(&wrapper, fs::Permissions::from_mode(0o700)).unwrap();
        Some(fixture)
    }

    /// Keep JJ startup config and environment independent of the test runner.
    fn native(&self, cwd: &Path) -> Command {
        let mut command = Command::new(&self.jj);
        command
            .env_clear()
            .env("PATH", "/usr/bin:/bin")
            .env("HOME", "/nonexistent")
            .env("XDG_CONFIG_HOME", self.root.0.join("jj-config"))
            .current_dir(cwd)
            .arg("--config-file")
            .arg(self.root.0.join("jj.toml"));
        command
    }

    /// Run Git directly to observe or change the disposable repositories.
    fn git_at(&self, path: &Path, argv: &[&str]) -> Output {
        test_git()
            .command()
            .arg("-C")
            .arg(path)
            .args(argv)
            .output()
            .unwrap()
    }

    /// Run a local JJ command without the push wrapper.
    fn run(&self, argv: &[&str]) -> String {
        ok(self.native(&self.checkout).args(argv).output().unwrap())
    }

    /// Prepare a restricted push, leaving rejected requests unexecuted.
    fn push(&self, selections: &[&str]) -> Result<Output> {
        let argument_file = self.root.0.join("git-argv");
        if argument_file.exists() {
            fs::remove_file(&argument_file).unwrap();
        }
        let options = ["--remote", "origin"]
            .into_iter()
            .chain(selections.iter().copied())
            .map(str::to_owned)
            .collect::<Vec<_>>();
        let mut command = self.native(&self.checkout);
        self.grant
            .prepare(&options, &authority(&self.checkout))?
            .configure(&mut command, &self.root.0.join("push-git"))?;
        Ok(command
            .env("JJ_PROXY_TEST_BINARY", env::current_exe().unwrap())
            .env("JJ_PROXY_TEST_GIT_ARGS", argument_file)
            .env("JJ_PROXY_TEST_SCRATCH", &self.root.0)
            .env("JJ_PROXY_TEST_LOCAL_REMOTE", &self.remote)
            .output()?)
    }

    /// Read JJ's actual Git push argument batch, if it reached transport.
    fn git_push_args(&self) -> Vec<String> {
        match fs::read_to_string(self.root.0.join("git-argv")) {
            Ok(raw) => nul_args(&raw),
            Err(error) if error.kind() == io::ErrorKind::NotFound => Vec::new(),
            Err(error) => panic!("read Git arguments: {error}"),
        }
    }

    /// Commit a distinct file change and return its full ID.
    fn commit(&self, contents: &str) -> String {
        fs::write(self.checkout.join("contents"), contents).unwrap();
        self.run(&["commit", "-m", contents]);
        self.run(&["log", "--no-graph", "-r", "@-", "-T", "commit_id"])
    }

    /// Read every published ref and ID, including any unintended updates.
    fn remote_refs(&self) -> String {
        ok(self.git_at(
            &self.remote,
            &["for-each-ref", "--format=%(refname) %(objectname)"],
        ))
    }

    /// Observe the tracking tip as imported by native JJ, not directly in Git.
    fn tracked_tip(&self, branch: &str) -> String {
        let tracked = format!("{branch}@origin");
        self.run(&["log", "--no-graph", "-r", &tracked, "-T", "commit_id"])
    }
}

/// Decode one NUL-terminated push argument vector recorded by the shell fixture.
fn nul_args(raw: &str) -> Vec<String> {
    raw.strip_suffix('\0')
        .unwrap()
        .split('\0')
        .map(str::to_owned)
        .collect()
}

#[test]
fn real_jj_updates_only_the_requested_branch_with_a_matching_lease() {
    let Some(fixture) = PushFixture::init(fixture_grant(URL, "dev+preview/").unwrap()) else {
        return;
    };
    let PushFixture {
        checkout, remote, ..
    } = &fixture;
    let git_at = |path: &Path, argv: &[&str]| fixture.git_at(path, argv);
    let run = |argv: &[&str]| fixture.run(argv);
    let push = |option: &str, value: &str| fixture.push(&[option, value]).unwrap();
    let commit = |contents: &str| fixture.commit(contents);
    let remote_tip = || ok(git_at(remote, &["rev-parse", REF]));
    let tracked_tip = || fixture.tracked_tip(BRANCH);

    // These local defaults must not expand the effect of the exact push.
    ok(git_at(checkout, &["config", "push.followTags", "true"]));
    ok(git_at(
        checkout,
        &["config", "remote.origin.mirror", "true"],
    ));

    let first = commit("first");
    ok(git_at(
        &checkout,
        &[
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.test",
            "tag",
            "-a",
            "not-for-push",
            &first,
            "-m",
            "do not push",
        ],
    ));
    ok(push("--named", &format!("{BRANCH}=@-")));
    assert_eq!(remote_tip(), first);
    assert_eq!(tracked_tip(), first);

    let second = commit("second");
    run(&["bookmark", "set", BRANCH, "-r", "@-"]);
    ok(push("--bookmark", BRANCH));
    assert_eq!(remote_tip(), second);
    assert_eq!(tracked_tip(), second);
    assert_eq!(
        ok(git_at(&remote, &["for-each-ref", "--format=%(refname)"])),
        REF
    );
    assert_eq!(
        ok(git_at(&remote, &["show", &format!("{REF}:contents")])),
        "second"
    );

    // Edit only the author of the published commit. The replacement shares
    // its parent and tree but is not a fast-forward from the remote tip.
    run(&[
        "metaedit",
        "--author",
        "Updated Author <updated@example.test>",
        "-r",
        BRANCH,
    ]);
    let rewritten = run(&["log", "--no-graph", "-r", BRANCH, "-T", "commit_id"]);
    assert_ne!(rewritten, second);
    for suffix in ["^", "^{tree}"] {
        let resolve = |commit: &str| {
            ok(git_at(
                &checkout,
                &["rev-parse", &format!("{commit}{suffix}")],
            ))
        };
        assert_eq!(resolve(&rewritten), resolve(&second));
    }

    // JJ still expects the original tip. Reject a changed tip even though
    // it happens to be the replacement's parent.
    ok(git_at(&remote, &["update-ref", REF, &first, &second]));
    let stale = push("--bookmark", BRANCH);
    assert!(
        !stale.status.success(),
        "push over changed remote tip succeeded"
    );
    assert_eq!(remote_tip(), first);
    assert_eq!(tracked_tip(), second);
    ok(git_at(&remote, &["update-ref", REF, &second, &first]));

    let other_url = "https://github.com/acme/other.git";
    for (key, value) in [
        ("remote.origin.pushurl".to_owned(), other_url),
        (format!("url.{other_url}.insteadOf"), URL),
    ] {
        ok(git_at(&checkout, &["config", &key, value]));
        let wrong_remote = push("--bookmark", BRANCH);
        assert!(!wrong_remote.status.success());
        assert!(
            String::from_utf8_lossy(&wrong_remote.stderr).contains("approved fetch and push URL"),
            "{}",
            String::from_utf8_lossy(&wrong_remote.stderr)
        );
        assert_eq!(remote_tip(), second);
        ok(git_at(&checkout, &["config", "--unset", &key]));
    }

    ok(push("--bookmark", BRANCH));
    assert_eq!(remote_tip(), rewritten);
    assert_eq!(tracked_tip(), rewritten);
    assert_eq!(
        ok(git_at(&remote, &["for-each-ref", "--format=%(refname)"])),
        REF
    );

    run(&["bookmark", "delete", BRANCH]);
    assert!(!push("--bookmark", BRANCH).status.success());
    assert_eq!(remote_tip(), rewritten);
}

#[test]
fn real_jj_pushes_explicit_bookmarks_from_two_namespaces_in_one_leased_batch() {
    const SIBLING: &str = "alt/sibling";
    const SIBLING_REF: &str = "refs/heads/alt/sibling";
    let grant = Grant::parse(
        r#"{"remote":"origin","url":"https://github.com/acme/demo.git","branch_prefix":["dev+preview/","alt/"]}"#,
    )
    .unwrap();
    let Some(fixture) = PushFixture::init(grant) else {
        return;
    };
    let assert_refs = |topic: &str, sibling: &str| {
        assert_eq!(
            fixture.remote_refs(),
            format!("{SIBLING_REF} {sibling}\n{REF} {topic}")
        );
    };
    let assert_tracking = |topic: &str, sibling: &str| {
        assert_eq!(fixture.tracked_tip(BRANCH), topic);
        assert_eq!(fixture.tracked_tip(SIBLING), sibling);
    };

    let first = fixture.commit("first");
    let second = fixture.commit("second");
    ok(fixture
        .push(&[
            "--named",
            &format!("{BRANCH}={first}"),
            &format!("--named={SIBLING}={second}"),
        ])
        .unwrap());
    assert_refs(&first, &second);
    assert_tracking(&first, &second);
    let argv = fixture.git_push_args();
    let end = argv.iter().position(|arg| arg == "--").unwrap();
    assert_eq!(
        argv[end + 2..].iter().cloned().collect::<BTreeSet<_>>(),
        [format!("{first}:{REF}"), format!("{second}:{SIBLING_REF}")].into()
    );
    assert_eq!(argv[end + 2..].len(), 2);

    let third = fixture.commit("third");
    fixture.run(&["bookmark", "set", BRANCH, "-r", "@-"]);
    let selected_bookmarks = ["--bookmark", BRANCH, "--bookmark=alt/sibling"];
    ok(fixture.push(&selected_bookmarks).unwrap());
    assert_refs(&third, &second);
    assert_tracking(&third, &second);
    let argv = fixture.git_push_args();
    let end = argv.iter().position(|arg| arg == "--").unwrap();
    // JJ omitted the already-matching sibling despite it being selected.
    assert_eq!(argv[end + 1..], ["origin", &format!("{third}:{REF}")]);

    let fourth = fixture.commit("fourth");
    fixture.run(&["bookmark", "set", BRANCH, "-r", "@-"]);
    fixture.run(&["bookmark", "set", SIBLING, "-r", "@-"]);
    ok(fixture.git_at(&fixture.remote, &["update-ref", REF, &first, &third]));
    let partial = fixture.push(&selected_bookmarks).unwrap();
    assert!(!partial.status.success(), "JJ must report the stale lease");
    let argv = fixture.git_push_args();
    assert!(
        argv.contains(&format!("--force-with-lease={REF}:{third}")),
        "missing stale lease in {argv:?}: {}",
        String::from_utf8_lossy(&partial.stderr)
    );
    assert!(argv.contains(&format!("--force-with-lease={SIBLING_REF}:{second}")));
    assert!(
        String::from_utf8_lossy(&partial.stderr).contains("stale info"),
        "{}",
        String::from_utf8_lossy(&partial.stderr)
    );
    assert_refs(&first, &fourth);
    assert_tracking(&third, &fourth);

    // Restore the tracked tip so the topic update would otherwise succeed.
    ok(fixture.git_at(&fixture.remote, &["update-ref", REF, &third, &first]));
    let outside = fixture.push(&["--bookmark", BRANCH, "--named=outside/topic=@-"]);
    assert!(outside.is_err());
    assert!(fixture.git_push_args().is_empty());
    assert_refs(&third, &fourth);
    assert_tracking(&third, &fourth);

    fixture.run(&["bookmark", "delete", SIBLING]);
    let deletion = fixture
        .push(&["--named=dev+preview/creation=@-", "--bookmark", SIBLING])
        .unwrap();
    assert!(!deletion.status.success());
    assert!(
        String::from_utf8_lossy(&deletion.stderr).contains("Git push cannot delete branches"),
        "{}",
        String::from_utf8_lossy(&deletion.stderr)
    );
    let argv = fixture.git_push_args();
    let end = argv.iter().position(|arg| arg == "--").unwrap();
    assert_eq!(
        argv[end + 1..],
        [
            "origin",
            &format!("{fourth}:refs/heads/dev+preview/creation"),
            &format!(":{SIBLING_REF}")
        ]
    );
    assert_refs(&third, &fourth);
    assert_tracking(&third, &fourth);
}
