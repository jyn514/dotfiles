use super::*;
use std::{
    env,
    os::{fd::FromRawFd, unix::fs::PermissionsExt},
    process::Output,
};

const URL: &str = "https://github.com/acme/demo.git";
const BRANCH: &str = "dev+preview/topic";
const REF: &str = "refs/heads/dev+preview/topic";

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
fn exact_github_url_and_explicit_single_branch_are_required() {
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
    for invocation in [
        args(["--remote", "origin", "--named", "dev+preview/topic=@-"]),
        args(["--bookmark=dev+preview/topic", "--remote=origin"]),
    ] {
        let context = grant.prepare(&invocation, &authority).unwrap();
        assert_eq!(context.reference, REF);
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
            "--bookmark",
            BRANCH,
        ]),
        args([
            "--remote",
            "origin",
            "--bookmark",
            BRANCH,
            "--named",
            "dev+preview/other=@-",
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
    ] {
        assert!(
            grant.prepare(&invocation, &authority).is_err(),
            "accepted {invocation:?}"
        );
    }
}

#[test]
fn actual_git_subprocess_must_request_one_leased_update_to_the_selected_branch() {
    let scratch = Scratch::create(&env::temp_dir()).unwrap();
    let context = GitContext {
        reference: REF.into(),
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
    let update = context.update(&invocation).unwrap();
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
        assert!(context.update(&bad).is_err(), "accepted {bad:?}");
    }
    let mut extra = invocation;
    extra.push(format!("{after}:refs/heads/dev+preview/sibling"));
    assert!(context.update(&extra).is_err());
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
        let arguments = fs::read_to_string(arguments_file)?;
        let argv = arguments
            .strip_suffix('\0')
            .unwrap()
            .split('\0')
            .map(str::to_owned)
            .collect::<Vec<_>>();
        let context: GitContext = serde_json::from_str(&env::var(GIT_CONTEXT)?)?;
        let update = context.update(&argv)?;
        let local = env::var("JJ_PROXY_TEST_LOCAL_REMOTE")?;
        let scratch = env::var("JJ_PROXY_TEST_SCRATCH")?;
        let porcelain_fd = nix::unistd::dup(3)?;
        // SAFETY: dup returned a new descriptor owned by this test process.
        let porcelain = unsafe { fs::File::from_raw_fd(porcelain_fd) };
        context.publish(update, &test_git(), Path::new(&scratch), |command| {
            command
                .args([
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

#[test]
fn real_jj_creates_and_fast_forwards_only_the_requested_branch() {
    let Some(jj) = crate::tests::real_jj() else {
        eprintln!("SKIP push workflow: no real JJ");
        return;
    };
    let scratch = Scratch::create(&env::temp_dir()).unwrap();
    let root = fs::canonicalize(&scratch.0).unwrap();
    let checkout = root.join("checkout");
    let remote = root.join("remote.git");
    let config = root.join("jj.toml");
    fs::write(&config, include_str!("../jj.toml")).unwrap();
    let git = test_git();
    let git_at = |path: &Path, argv: &[&str]| {
        git.command()
            .args(["-C", path.to_str().unwrap()])
            .args(argv)
            .output()
            .unwrap()
    };
    let native = |cwd: &Path| {
        let mut command = Command::new(&jj);
        command
            .env_clear()
            .env("PATH", "/usr/bin:/bin")
            .env("HOME", "/nonexistent")
            .env("XDG_CONFIG_HOME", root.join("jj-config"))
            .current_dir(cwd)
            .arg("--config-file")
            .arg(&config);
        command
    };
    let run = |argv: &[&str]| ok(native(&checkout).args(argv).output().unwrap());
    ok(native(&root)
        .args(["git", "init", "--colocate"])
        .arg(&checkout)
        .output()
        .unwrap());
    ok(git_at(&root, &["init", "--bare", remote.to_str().unwrap()]));
    ok(git_at(&checkout, &["remote", "add", "origin", URL]));
    // These local defaults must not expand the effect of the exact push.
    ok(git_at(&checkout, &["config", "push.followTags", "true"]));
    ok(git_at(
        &checkout,
        &["config", "remote.origin.mirror", "true"],
    ));

    let wrapper = root.join("push-git");
    fs::write(
        &wrapper,
        include_str!("../tests/fixtures/push-transport.sh"),
    )
    .unwrap();
    fs::set_permissions(&wrapper, fs::Permissions::from_mode(0o700)).unwrap();
    let grant = fixture_grant(URL, "dev+preview/").unwrap();
    let authority = authority(&checkout);
    let push = |option: &str, value: &str| {
        let options = args(["--remote", "origin", option, value]);
        let mut command = native(&checkout);
        grant
            .prepare(&options, &authority)
            .unwrap()
            .configure(&mut command, &wrapper)
            .unwrap();
        command
            .env("JJ_PROXY_TEST_BINARY", env::current_exe().unwrap())
            .env("JJ_PROXY_TEST_GIT_ARGS", root.join("git-argv"))
            .env("JJ_PROXY_TEST_SCRATCH", &root)
            .env("JJ_PROXY_TEST_LOCAL_REMOTE", &remote)
            .output()
            .unwrap()
    };
    let commit = |contents: &str| {
        fs::write(checkout.join("contents"), contents).unwrap();
        run(&["commit", "-m", contents]);
        run(&["log", "--no-graph", "-r", "@-", "-T", "commit_id"])
    };
    let remote_tip = || ok(git_at(&remote, &["rev-parse", REF]));
    let tracked = format!("{BRANCH}@origin");
    let tracked_tip = || run(&["log", "--no-graph", "-r", &tracked, "-T", "commit_id"]);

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

    // A changed remote tip invalidates the lease, even if the new tip would
    // otherwise still be an ancestor of the proposed update.
    commit("third");
    run(&["bookmark", "set", BRANCH, "-r", "@-"]);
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

    // A normal JJ push proposes a lease for the current remote tip even when
    // the local bookmark diverges. The proxy must check ancestry independently.
    run(&["new", "root()"]);
    commit("different history");
    run(&["bookmark", "set", BRANCH, "--allow-backwards", "-r", "@-"]);
    let divergent = push("--bookmark", BRANCH);
    assert!(!divergent.status.success());
    assert!(
        String::from_utf8_lossy(&divergent.stderr).contains("would not fast-forward"),
        "{}",
        String::from_utf8_lossy(&divergent.stderr)
    );
    assert_eq!(remote_tip(), second);
    assert_eq!(tracked_tip(), second);

    run(&["bookmark", "delete", BRANCH]);
    assert!(!push("--bookmark", BRANCH).status.success());
    assert_eq!(remote_tip(), second);
}
