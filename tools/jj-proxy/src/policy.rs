use color_eyre::eyre::{bail, eyre, Result, WrapErr};
use serde::Deserialize;
use std::collections::BTreeMap;
use std::path::Path;

/// The permissions granted for the selected repository target.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Access {
    Inspect,
    Mutate,
    LinkedWorkspace,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Decision {
    pub read_only: bool,
    pub updates_author: bool,
    pub argv: Vec<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct PolicyFile {
    global: GlobalPolicy,
    inspect: BTreeMap<String, RuleSpec>,
    mutate: BTreeMap<String, RuleSpec>,
    #[serde(default, rename = "linked-workspace")]
    linked_workspace: BTreeMap<String, RuleSpec>,
    // This table cannot authorize push. Only the separate launcher grant
    // can enable the restricted push path.
    #[serde(default, rename = "when")]
    _when: toml::Table,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct GlobalPolicy {
    forbidden_options: Vec<String>,
    forbidden_prefixes: Vec<String>,
}

#[derive(Deserialize)]
#[serde(untagged)]
enum RuleSpec {
    Enabled(bool),
    Details(RuleDetails),
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RuleDetails {
    subcmds: Option<Vec<String>>,
    #[serde(default)]
    updates_author: bool,
}

struct CommandRule {
    path: Vec<String>,
    updates_author: bool,
}

pub struct Policy {
    global: GlobalPolicy,
    inspect: Vec<CommandRule>,
    mutate: Vec<CommandRule>,
    linked_workspace: Vec<CommandRule>,
}

fn command_token(value: &str) -> Result<()> {
    if value.is_empty() || value.contains('\0') || value.chars().any(char::is_whitespace) {
        bail!("policy command must be one nonempty token: {value:?}");
    }
    Ok(())
}

fn expand_rules(specs: BTreeMap<String, RuleSpec>) -> Result<Vec<CommandRule>> {
    let mut rules = Vec::new();
    for (command, spec) in specs {
        let path: Vec<String> = command.split_whitespace().map(str::to_owned).collect();
        if path.is_empty() { bail!("policy command prefix must not be empty: {command:?}"); }
        for token in &path { command_token(token)?; }
        let spec = match spec {
            RuleSpec::Enabled(true) => RuleDetails { subcmds: None, updates_author: false },
            RuleSpec::Enabled(false) => bail!("policy rule must be true or a table; omit {command} to deny it"),
            RuleSpec::Details(details) => details,
        };
        match spec.subcmds {
            None => rules.push(CommandRule { path, updates_author: spec.updates_author }),
            Some(subcmds) => {
                if subcmds.is_empty() { bail!("policy subcmds must not be empty: {command}"); }
                for subcmd in subcmds {
                    command_token(&subcmd)?;
                    let mut subcmd_path = path.clone();
                    subcmd_path.push(subcmd);
                    rules.push(CommandRule { path: subcmd_path, updates_author: spec.updates_author });
                }
            }
        }
    }
    Ok(rules)
}

impl Policy {
    /// Load a caller-selected trusted file once. Request data must not select this path.
    pub fn load(path: &Path) -> Result<Self> {
        let text = std::fs::read_to_string(path)
            .wrap_err_with(|| format!("cannot read command policy: {}", path.display()))?;
        Self::parse(&text)
            .wrap_err_with(|| format!("invalid command policy: {}", path.display()))
    }

    pub fn validate_inspect(&self, argv: &[String]) -> Result<Decision> {
        self.validate_with_help(argv, Access::Inspect, |_| Ok(false))
    }

    pub fn validate(&self, argv: &[String]) -> Result<Decision> {
        self.validate_with_help(argv, Access::Mutate, |_| Ok(false))
    }

    pub fn validate_with_help(&self, argv: &[String], access: Access,
        check_help_path: impl FnOnce(&[String]) -> Result<bool>,
    ) -> Result<Decision> {
        validate_shape(argv)?;
        reject_security_options(&self.global, argv)?;
        if let Some(path) = help_path(argv) {
            // Plain words could be positional operands. JJ must recognize
            // every word as part of the command before we grant help access.
            if check_help_path(path)? {
                return Ok(Decision { read_only: true, updates_author: false, argv: argv.to_vec() });
            }
        }
        evaluate_command(self, argv, access)
    }

    pub fn parse(text: &str) -> Result<Self> {
        let file: PolicyFile = toml::from_str(text)?;
        Ok(Self {
            global: file.global,
            inspect: expand_rules(file.inspect)?,
            mutate: expand_rules(file.mutate)?,
            linked_workspace: expand_rules(file.linked_workspace)?,
        })
    }

    fn rule_for(&self, argv: &[String], access: Access) -> Result<&CommandRule> {
        // Mutation entries take precedence over inspection permissions. Among
        // mutation tables, the longest prefix wins; ordinary mutation wins a
        // tie to preserve its existing author-hook behavior.
        let ordinary = self.mutate.iter()
            .filter(|rule| access != Access::Inspect && argv.starts_with(&rule.path))
            .max_by_key(|rule| rule.path.len());
        let linked = self.linked_workspace.iter()
            .filter(|rule| access == Access::LinkedWorkspace && argv.starts_with(&rule.path))
            .max_by_key(|rule| rule.path.len());
        let mutation_rule = match (ordinary, linked) {
            (Some(ordinary), Some(linked)) if linked.path.len() > ordinary.path.len() => Some(linked),
            (Some(ordinary), _) => Some(ordinary),
            (None, linked) => linked,
        };
        mutation_rule.or_else(|| self.inspect.iter()
            .filter(|rule| argv.starts_with(&rule.path))
            .max_by_key(|rule| rule.path.len()))
            .ok_or_else(|| eyre!("command is not allowed: {}", argv.first().map(String::as_str).unwrap_or("")))
    }
}

fn option_name(arg: &str) -> &str { arg.split_once('=').map_or(arg, |pair| pair.0) }

fn reject_security_options(global: &GlobalPolicy, args: &[String]) -> Result<()> {
    for arg in args {
        let option = option_name(arg);
        if global.forbidden_options.iter().any(|forbidden| forbidden == option)
            || arg.starts_with("-R")
            || global.forbidden_prefixes.iter().any(|prefix| option.starts_with(prefix))
        {
            bail!("security-sensitive option is not allowed: {option}");
        }
    }
    Ok(())
}

/// Separate the global repository selector before command-policy validation.
/// The trusted server resolves the value; no client-provided access mode follows it.
pub fn extract_repository(argv: &[String]) -> Result<(Option<String>, Vec<String>)> {
    let mut repository = None;
    let mut command = Vec::with_capacity(argv.len());
    let mut index = 0;
    let mut positional = false;
    while index < argv.len() {
        let arg = &argv[index];
        if arg == "--" { positional = true; }
        let value = if !positional && (arg == "-R" || arg == "--repository") {
            index += 1;
            Some(argv.get(index).ok_or_else(|| eyre!("{arg} requires a path"))?.as_str())
        } else if !positional {
            arg.strip_prefix("--repository=").or_else(|| arg.strip_prefix("-R"))
        } else { None };
        if let Some(value) = value {
            if repository.is_some() { bail!("repository selector may appear only once"); }
            if value.is_empty() || value.contains('\0') { bail!("repository selector is empty or invalid"); }
            repository = Some(value.to_owned());
        } else { command.push(arg.clone()); }
        index += 1;
    }
    Ok((repository, command))
}

/// Remove operation selectors only for command matching. Preserve the original
/// argv for JJ, and stop at `--` so literal operands cannot select execution mode.
fn operation_command(argv: &[String]) -> Result<(Vec<String>, bool)> {
    let mut command = Vec::with_capacity(argv.len());
    let mut selected = false;
    let mut args = argv.iter();
    while let Some(arg) = args.next() {
        if arg == "--" {
            command.push(arg.clone());
            command.extend(args.cloned());
            break;
        }
        if matches!(option_name(arg), "--at-operation" | "--at-op") {
            let value = match arg.split_once('=') {
                Some((_, value)) => value,
                None => args.next().ok_or_else(|| eyre!("{arg} requires an operation"))?,
            };
            if value.is_empty() || value.starts_with('-') {
                bail!("operation selector requires a nonempty operation: {arg}");
            }
            selected = true;
        } else {
            command.push(arg.clone());
        }
    }
    Ok((command, selected))
}

fn help_path(argv: &[String]) -> Option<&[String]> {
    let (flag, path) = argv.split_last()?;
    (matches!(flag.as_str(), "-h" | "--help") && !path.is_empty() && path.iter().all(|word| {
        word.as_bytes().first().is_some_and(u8::is_ascii_alphanumeric)
            && word.bytes().all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_'))
    })).then_some(path)
}

#[cfg(test)]
fn evaluate(policy: &Policy, argv: &[String], inspect: bool) -> Result<Decision> {
    policy.validate_with_help(argv, if inspect { Access::Inspect } else { Access::Mutate }, |_| Ok(false))
}

fn evaluate_command(policy: &Policy, argv: &[String], access: Access) -> Result<Decision> {
    let (command, operation_selected) = operation_command(argv)?;
    if matches!(command.as_slice(), [git, subcmd, ..] if git == "git" && (subcmd == "push" || subcmd.starts_with('-'))) {
        // A broad `git` rule must not let global options between `git` and
        // `push` route an unchecked push through the generic executor.
        bail!("git push requires the proxy's restricted push path; name Git subcommands before options");
    }
    let access = if operation_selected { Access::Inspect } else { access };
    let rule = policy.rule_for(&command, access)?;
    Ok(Decision {
        read_only: access == Access::Inspect,
        updates_author: rule.updates_author,
        argv: argv.to_vec(),
    })
}

fn validate_shape(argv: &[String]) -> Result<()> {
    if argv.is_empty() || argv.len() > 256 { bail!("expected between 1 and 256 arguments"); }
    if argv.iter().any(|arg| arg.contains('\0') || arg.len() > 65_536) { bail!("argument contains NUL or is too long"); }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    fn checked_in_policy() -> Result<Policy> {
        Policy::load(Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/policy.toml")))
    }
    fn validate(args: &[String]) -> Result<Decision> {
        checked_in_policy()?.validate(args)
    }
    fn validate_inspect(args: &[String]) -> Result<Decision> {
        checked_in_policy()?.validate_inspect(args)
    }
    fn check(args: &[&str]) -> bool {
        validate(&args.iter().map(|s| s.to_string()).collect::<Vec<_>>()).is_ok()
    }
    const COMPACT_POLICY: &str = include_str!("../tests/fixtures/compact-policy.toml");

    #[test]
    fn linked_workspace_adds_permissions_without_changing_inspection() {
        let policy = checked_in_policy().unwrap();
        let decide = |args: &[&str], access| policy.validate_with_help(
            &args.iter().map(|arg| (*arg).to_owned()).collect::<Vec<_>>(), access, |_| Ok(false),
        );
        for access in [Access::Inspect, Access::Mutate, Access::LinkedWorkspace] {
            let list = decide(&["sparse", "list"], access).unwrap();
            assert_eq!(list.read_only, access == Access::Inspect);
            assert!(!list.updates_author);
            for args in [&["sparse", "set", "--add", "src"][..], &["sparse", "reset"]] {
                let decision = decide(args, access);
                if access == Access::LinkedWorkspace {
                    let decision = decision.unwrap();
                    assert!(!decision.read_only);
                    assert!(!decision.updates_author);
                    assert_eq!(decision.argv, args);
                } else {
                    assert!(decision.is_err(), "allowed {args:?} for {access:?}");
                }
            }
            assert!(decide(&["sparse", "edit"], access).is_err());
            assert!(decide(&["sparse", "set", "--at-op=@-", "--add", "src"], access).is_err());
            assert!(decide(&["sparse", "reset", "--at-op=@-"], access).is_err());
            assert!(decide(&["sparse", "set", "--config=x"], access).is_err());
        }
        assert!(decide(&["commit"], Access::LinkedWorkspace).unwrap().updates_author);
        let historical = decide(&["sparse", "list", "--at-op=@-"], Access::LinkedWorkspace).unwrap();
        assert!(historical.read_only);
        let help = policy.validate_with_help(&["sparse".into(), "set".into(), "--help".into()],
            Access::LinkedWorkspace, |_| Ok(true)).unwrap();
        assert!(help.read_only);
        assert!(!help.updates_author);
    }

    #[test]
    fn history_recovery_commands_require_mutation_permissions() {
        let policy = checked_in_policy().unwrap();
        for args in [&["undo"][..], &["redo"], &["revert", "-r", "@-", "--onto", "@"]] {
            let argv = args.iter().map(|arg| (*arg).to_owned()).collect::<Vec<_>>();
            let decision = policy.validate(&argv).unwrap();
            assert!(!decision.read_only);
            assert!(!decision.updates_author);
            assert!(policy.validate_inspect(&argv).is_err());
        }
    }

    #[test]
    fn linked_workspace_rules_use_longest_mutation_prefix_and_ordinary_wins_ties() {
        let text = format!("{COMPACT_POLICY}\n[linked-workspace]\n\
            change = {{ updates_author = false }}\n\
            \"history restore detail\" = {{ updates_author = true }}\n\
            \"change create\" = {{ updates_author = false }}\n\
            extra = {{ subcmds = [\"do\"], updates_author = true }}\n");
        let policy = Policy::parse(&text).unwrap();
        let decide = |args: &[&str], access| policy.validate_with_help(
            &args.iter().map(|arg| (*arg).to_owned()).collect::<Vec<_>>(), access, |_| Ok(false),
        );
        // Ordinary mutation wins against a shorter linked rule and at equal length.
        assert!(decide(&["change", "amend"], Access::LinkedWorkspace).unwrap().updates_author);
        assert!(decide(&["change", "create"], Access::LinkedWorkspace).unwrap().updates_author);
        // A more specific linked rule wins over an ordinary mutation rule.
        assert!(decide(&["history", "restore", "detail"], Access::LinkedWorkspace).unwrap().updates_author);
        assert!(!decide(&["history", "restore", "detail"], Access::Mutate).unwrap().updates_author);
        assert!(decide(&["extra", "do"], Access::LinkedWorkspace).unwrap().updates_author);
        assert!(decide(&["extra", "do"], Access::Mutate).is_err());
        assert!(decide(&["extra", "do"], Access::Inspect).is_err());
        assert!(decide(&["extra", "do", "--at-op=@-"], Access::LinkedWorkspace).is_err());
        assert!(decide(&["extra", "other"], Access::LinkedWorkspace).is_err());
        assert!(Policy::parse(&text.replace("extra = { subcmds = [\"do\"], updates_author = true }", "extra = false")).is_err());
        let old_policy = Policy::parse(COMPACT_POLICY).unwrap();
        for args in [vec!["state"], vec!["change", "create"], vec!["history", "restore"], vec!["extra", "do"]] {
            let argv = args.into_iter().map(str::to_owned).collect::<Vec<_>>();
            let ordinary = old_policy.validate_with_help(&argv, Access::Mutate, |_| Ok(false));
            let linked = old_policy.validate_with_help(&argv, Access::LinkedWorkspace, |_| Ok(false));
            assert_eq!(ordinary.ok(), linked.ok(), "old policy differs for {argv:?}");
        }
        let broad = Policy::parse(&format!("{COMPACT_POLICY}\n[linked-workspace]\ngit = true\n")).unwrap();
        for argv in [vec!["git", "push"], vec!["git", "--quiet", "push"], vec!["git", "fetch", "--blocked=x"]] {
            let argv = argv.into_iter().map(str::to_owned).collect::<Vec<_>>();
            assert!(broad.validate_with_help(&argv, Access::LinkedWorkspace, |_| Ok(false)).is_err());
        }
    }

    #[test]
    fn loaded_instances_use_their_selected_files_without_shared_state() {
        let ordinary = checked_in_policy().unwrap();
        let compact = Policy::load(Path::new(concat!(env!("CARGO_MANIFEST_DIR"),
            "/tests/fixtures/compact-policy.toml"))).unwrap();
        let status = ["status".to_owned()];
        let state = ["state".to_owned()];
        assert!(ordinary.validate_inspect(&status).is_ok());
        assert!(ordinary.validate_inspect(&state).is_err());
        assert!(compact.validate_inspect(&state).is_ok());
        assert!(compact.validate_inspect(&status).is_err());
    }

    #[test]
    fn missing_and_invalid_policy_files_return_errors_without_fallback() {
        let missing = Path::new(concat!(env!("CARGO_MANIFEST_DIR"),
            "/tests/fixtures/missing-policy.toml"));
        let error = Policy::load(missing).err().expect("missing policy was accepted");
        assert!(error.to_string().contains("cannot read command policy"));
        assert!(error.to_string().contains(missing.to_str().unwrap()));
        let invalid = Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/Cargo.toml"));
        let error = Policy::load(invalid).err().expect("invalid policy was accepted");
        assert!(error.to_string().contains("invalid command policy"));
        assert!(error.to_string().contains(invalid.to_str().unwrap()));
    }

    #[test]
    fn true_rules_are_equivalent_to_empty_tables() {
        let shorthand = Policy::parse(COMPACT_POLICY).unwrap();
        let tables = Policy::parse(&COMPACT_POLICY.replace("state = true", "state = {}")
            .replace("files = true", "files = {}")).unwrap();
        for (command, inspect) in [("state", true), ("state", false), ("files", false)] {
            let argv = [command, "operand"].map(str::to_owned);
            assert_eq!(
                evaluate(&shorthand, &argv, inspect).unwrap(),
                evaluate(&tables, &argv, inspect).unwrap(),
            );
        }
    }

    #[test]
    fn compact_rules_expand_and_mutation_inherits_inspection() {
        let policy = Policy::parse(COMPACT_POLICY).unwrap();
        let decide = |args: &[&str], inspect| evaluate(
            &policy, &args.iter().map(|arg| (*arg).to_owned()).collect::<Vec<_>>(), inspect,
        );
        for inspect in [true, false] {
            for args in [vec!["state", "operand"], vec!["history", "list", "--future-option"], vec!["history", "show"]] {
                let decision = decide(&args, inspect).unwrap();
                assert_eq!(decision.read_only, inspect);
                assert!(!decision.updates_author);
                assert_eq!(decision.argv, args);
            }
            for args in [vec!["history"], vec!["history", "unknown"], vec!["state", "--blocked=x"], vec!["history", "list", "--private-key"]] {
                assert!(decide(&args, inspect).is_err(), "accepted {args:?} in inspect={inspect}");
            }
        }
        for subcmd in ["create", "amend"] {
            assert!(decide(&["change", subcmd], false).unwrap().updates_author);
            assert!(decide(&["change", subcmd], true).is_err());
        }
        assert!(decide(&["history", "restore"], false).is_ok());
        assert!(decide(&["history", "restore"], true).is_err());
        assert!(decide(&["files", "future-subcommand", "operand"], false).is_ok());
        assert!(decide(&["files", "future-subcommand"], true).is_err());
    }

    #[test]
    fn command_prefix_keys_support_arbitrary_depth_and_single_token_subcommands() {
        let grouped = Policy::parse(&COMPACT_POLICY.replace("state = true", concat!(
            "\"git remote\" = { subcmds = [\"list\"] }\n",
            "\"future nested command leaf\" = {}\n",
            "\"  spaced\\t prefix  \" = true",
        ))).unwrap();
        let flat = Policy::parse(&COMPACT_POLICY.replace("state = true", concat!(
            "\"git remote list\" = true\n",
            "\"future nested command leaf\" = true\n",
            "\"spaced prefix\" = {}",
        ))).unwrap();
        for inspect in [true, false] {
            for args in [
                vec!["git", "remote", "list"],
                vec!["git", "remote", "list", "--future-option", "operand"],
                vec!["future", "nested", "command", "leaf", "operand"],
                vec!["spaced", "prefix", "operand"],
            ] {
                let argv = args.into_iter().map(str::to_owned).collect::<Vec<_>>();
                let decision = evaluate(&grouped, &argv, inspect).unwrap();
                assert_eq!(decision, evaluate(&flat, &argv, inspect).unwrap());
                assert_eq!(decision.argv, argv);
                assert_eq!(decision.read_only, inspect);
            }
            for args in [
                vec!["git", "remote"], vec!["git", "remote", "add"], vec!["git", "remote", "listing"],
                vec!["git remote", "list"], vec!["git", "remote list"],
                vec!["future", "nested", "command"],
                vec!["git", "remote", "list", "--blocked=x"],
                vec!["future", "nested", "command", "leaf", "--private-key"],
            ] {
                let argv = args.into_iter().map(str::to_owned).collect::<Vec<_>>();
                assert!(evaluate(&grouped, &argv, inspect).is_err(), "accepted {argv:?}");
                assert!(evaluate(&flat, &argv, inspect).is_err(), "accepted {argv:?}");
            }
        }
    }

    #[test]
    fn longest_prefix_selects_hooks_with_mutation_precedence() {
        let text = COMPACT_POLICY.replace("state = true", concat!(
            "history = true\n",
            "\"history nested\" = { subcmds = [\"create\", \"amend\"], updates_author = true }",
        )).replace("history = { subcmds = [\"list\", \"show\"] }", "")
            .replace("history = { subcmds = [\"restore\"] }", concat!(
                "history = { updates_author = true }\n",
                "\"history list\" = { updates_author = false }",
            ));
        let policy = Policy::parse(&text).unwrap();
        for inspect in [true, false] {
            for (args, updates_author) in [
                (vec!["history", "nested", "create"], true),
                (vec!["history", "nested", "amend", "operand"], true),
                (vec!["history", "nested", "other"], !inspect),
                (vec!["history", "list"], false),
            ] {
                let argv = args.into_iter().map(str::to_owned).collect::<Vec<_>>();
                assert_eq!(evaluate(&policy, &argv, inspect).unwrap().updates_author,
                    updates_author, "wrong author hook for {argv:?} in inspect={inspect}");
            }
        }
        let text = text.replace("history = { updates_author = true }", "history = { updates_author = false }");
        let policy = Policy::parse(&text).unwrap();
        let argv = ["history", "nested", "create"].map(str::to_owned);
        assert!(policy.validate_inspect(&argv).unwrap().updates_author);
        assert!(!policy.validate(&argv).unwrap().updates_author);
    }

    #[test]
    fn editing_policy_changes_permissions_and_author_hooks() {
        let text = COMPACT_POLICY.replace("\"list\", \"show\"", "\"search\"")
            .replace("updates_author = true", "updates_author = false")
            .replace("[mutate]", "[mutate]\nstate = { updates_author = true }");
        let policy = Policy::parse(&text).unwrap();
        for inspect in [true, false] {
            let state = evaluate(&policy, &["state".into()], inspect).unwrap();
            assert_eq!(state.read_only, inspect);
            assert_eq!(state.updates_author, !inspect);
            assert!(evaluate(&policy, &["history".into(), "search".into()], inspect).is_ok());
            assert!(evaluate(&policy, &["history".into(), "show".into()], inspect).is_err());
        }
        assert!(!evaluate(&policy, &["change".into(), "create".into()], false).unwrap().updates_author);
    }

    #[test]
    fn malformed_compact_rules_fail_instead_of_broadening_permissions() {
        for invalid in [
            COMPACT_POLICY.replace("subcmds =", "subcommands ="),
            COMPACT_POLICY.replace("[\"list\", \"show\"]", "[]"),
            COMPACT_POLICY.replace("[\"list\", \"show\"]", "[\"\"]"),
            COMPACT_POLICY.replace("[\"list\", \"show\"]", "[\"list show\"]"),
            COMPACT_POLICY.replace("state = true", "\"\" = true"),
            COMPACT_POLICY.replace("state = true", "\"   \" = true"),
            COMPACT_POLICY.replace("state = true", "\"git \\u0000 fetch\" = true"),
            COMPACT_POLICY.replace("state = true", "state = { prefix = true }"),
            COMPACT_POLICY.replace("state = true", "state = { kind = \"git-fetch\" }"),
            COMPACT_POLICY.replace("state = true", "state = { approved_remote = true }"),
            COMPACT_POLICY.replace("state = true", "state = false"),
            COMPACT_POLICY.replace("state = true", "state = \"true\""),
        ] {
            assert!(Policy::parse(&invalid).is_err(), "accepted invalid policy: {invalid}");
        }
    }

    #[test]
    fn conditional_host_policy_does_not_authorize_unchecked_push() {
        let text = COMPACT_POLICY.replace("[mutate]", "[mutate]\ngit = {}");
        let conditional = format!("{text}\n[when.\"checkout-under:~/src/acme\".push]\nremote = \"origin\"\ngithub_owner = \"acme\"\nbranch_prefix = \"jyn/\"\n");
        let policy = Policy::parse(&conditional).unwrap();
        assert!(policy.validate(&["git", "fetch"].map(str::to_owned)).is_ok());
        for command in [vec!["git", "push"], vec!["git", "--quiet", "push"],
            vec!["git", "--at-operation=@-", "push"]] {
            assert!(policy.validate(&command.into_iter().map(str::to_owned).collect::<Vec<_>>()).is_err());
        }
        assert!(Policy::parse(&format!("{}\n[unknown]\n", COMPACT_POLICY)).is_err());
    }

    #[test]
    fn fetch_preserves_remote_selection_for_jj() {
        for args in [
            vec!["git", "fetch"],
            vec!["git", "fetch", "--remote", "upstream"],
            vec!["git", "fetch", "--remote=contributor", "--branch", "main"],
            vec!["git", "fetch", "--remote", "origin", "--remote", "upstream"],
            vec!["git", "fetch", "--all-remotes"],
        ] {
            let argv = args.into_iter().map(str::to_owned).collect::<Vec<_>>();
            let decision = validate(&argv).unwrap();
            assert_eq!(decision.argv, argv);
            assert!(!decision.read_only);
            assert!(validate_inspect(&argv).is_err());
        }
    }

    #[test]
    fn fetch_still_requires_command_permission() {
        let argv = ["git", "fetch", "--remote", "upstream"].map(str::to_owned);
        let unauthorized = Policy::parse(COMPACT_POLICY).unwrap();
        assert!(unauthorized.validate(&argv).is_err());
        let broad = Policy::parse(&COMPACT_POLICY.replace("[mutate]", "[mutate]\ngit = {}")).unwrap();
        assert_eq!(broad.validate(&argv).unwrap().argv, argv);
        assert!(broad.validate_inspect(&argv).is_err());
    }

    #[test]
    fn leaves_ordinary_validation_to_jj() {
        assert!(check(&["log", "--future-jj-option", "value"]));
        assert!(check(&["op", "log"]));
        assert!(check(&["op", "show", "@"]));
        assert!(check(&["op", "log", "--at-operation", "@-"]));
        assert!(check(&["help"]));
        assert!(check(&["git", "root"]));
        assert!(check(&["commit", "-m", "literal; $(touch nope)", "src/main.rs"]));
        assert!(check(&["git", "fetch", "--remote", "origin", "--branch", "main"]));
        assert!(check(&["workspace", "list"]));
        assert!(check(&["file", "show", "src/main.rs"]));
    }
    #[test]
    fn decisions_describe_execution_effects() {
        let commit = validate(&["commit".into()]).unwrap();
        assert!(commit.updates_author);
        assert!(!commit.read_only);
        let fetch = validate(&["git".into(), "fetch".into()]).unwrap();
        assert_eq!(fetch.argv, ["git", "fetch"]);
    }
    #[test]
    fn rejects_escape_surfaces() {
        for args in [
            &["util", "exec", "sh"][..], &["debug", "operation"][..], &["op", "restore", "@-"][..], &["git", "push"][..],
            &["git", "init"][..], &["config", "set", "x", "y"][..], &["diff", "--tool", "/tmp/x"][..],
            &["status", "--repository", "/tmp/x"][..], &["log", "--config", "aliases.x=util exec"][..],
            &["workspace", "list", "--repository", "/tmp/x"][..], &["file", "show", "--repository", "/tmp/x", "src/main.rs"][..],
            &["git", "remote", "add", "test", "url"][..],
            &["git", "remote", "set-url", "origin", "url"][..],
            &["git", "fetch", "--config", "git.fetch=upstream"][..], &["push"][..],
        ] { assert!(!check(args), "accepted {args:?}"); }
    }
    #[test]
    fn version_flag_is_allowed_without_bypassing_security_options() {
        let policy = checked_in_policy().unwrap();
        for inspect in [true, false] {
            for argument in ["version", "--version"] {
                let argv = [argument.to_owned()];
                let decision = evaluate(&policy, &argv, inspect).unwrap();
                assert_eq!(decision.argv, argv);
                assert_eq!(decision.read_only, inspect);
                assert!(!decision.updates_author);
            }
            for option in ["--config=ui.editor=evil", "--ignore-working-copy"] {
                for args in [["--version", option], [option, "--version"]] {
                    let argv = args.map(str::to_owned);
                    assert!(evaluate(&policy, &argv, inspect).is_err(),
                        "accepted {argv:?} in inspect={inspect}");
                }
            }
            for option in ["--version=1", "--help", "--no-pager"] {
                assert!(evaluate(&policy, &[option.to_owned()], inspect).is_err());
            }
        }
    }

    #[test]
    fn only_a_command_path_followed_by_a_help_flag_gets_help_admission() {
        let policy = checked_in_policy().unwrap();
        for inspect in [true, false] {
            for args in [&["tag", "--help"][..], &["git", "remote", "remove", "-h"], &["commit", "-h"]] {
                let argv = args.iter().map(|arg| (*arg).to_owned()).collect::<Vec<_>>();
                let decision = policy.validate_with_help(&argv, if inspect { Access::Inspect } else { Access::Mutate }, |path| {
                    assert_eq!(path, &args[..args.len() - 1]);
                    Ok(true)
                }).unwrap();
                assert_eq!(decision.argv, argv);
                assert!(decision.read_only);
                assert!(!decision.updates_author);
            }
            for args in [
                &["tag", "--", "--help"][..], &["tag", "--help", "other"],
                &["tag", "--help=true"], &["tag", "--config=x", "--help"],
                &["tag", "--no-pager", "-h"], &["tag", "-qh"], &["tag", "", "-h"],
            ] {
                let argv = args.iter().map(|arg| (*arg).to_owned()).collect::<Vec<_>>();
                assert!(policy.validate_with_help(&argv, if inspect { Access::Inspect } else { Access::Mutate }, |_| panic!("checked {args:?}")).is_err(),
                    "accepted {args:?}");
            }
        }
    }

    #[test]
    fn rejects_caller_working_copy_suppression_in_both_modes() {
        let policy = checked_in_policy().unwrap();
        let forbidden = [
            vec!["--ignore-working-copy"], vec!["--ignore-working-copy=true"],
        ];
        for (inspect, command) in [
            (true, vec!["status", "--no-pager"]),
            (false, vec!["status", "--no-pager"]),
            (true, vec!["op", "log", "--no-pager"]),
            (false, vec!["op", "log", "--no-pager"]),
            (false, vec!["commit", "-m", "ordinary change"]),
        ] {
            let ordinary = command.iter().map(|value| (*value).to_owned()).collect::<Vec<_>>();
            assert!(evaluate(&policy, &ordinary, inspect).is_ok());
            for option in &forbidden {
                // Reject controls at every argument position, also after a
                // repository selector is stripped from the caller's request.
                for position in 0..=command.len() {
                    let mut argv = command.clone();
                    argv.splice(position..position, option.iter().copied());
                    for selector in [vec![], vec!["-R", "/home/codex/src/selected"]] {
                        let input = [selector, argv.clone()].concat()
                            .into_iter().map(str::to_owned).collect::<Vec<_>>();
                        let (_, extracted) = extract_repository(&input).unwrap();
                        assert!(evaluate(&policy, &extracted, inspect).is_err(),
                            "accepted {input:?} in inspect={inspect}");
                    }
                }
            }
        }
    }

    #[test]
    fn operation_selectors_require_inspection_permissions_and_preserve_argv() {
        let policy = checked_in_policy().unwrap();
        for inspect in [false, true] {
            for command in [
                vec!["log", "-r", "@"], vec!["op", "show", "@"],
                vec!["file", "show", "src/main.rs"], vec!["git", "remote", "list"],
                vec!["--version"],
            ] {
                for selector in [
                    vec!["--at-op", "@-"], vec!["--at-op=@-"],
                    vec!["--at-operation", "@-"], vec!["--at-operation=@-"],
                ] {
                    for position in 0..=command.len() {
                        let mut argv = command.clone();
                        argv.splice(position..position, selector.iter().copied());
                        // Repository extraction must not erase the operation selector.
                        for repository in [vec![], vec!["-R", "/home/codex/src/selected"]] {
                            let input = [repository, argv.clone()].concat()
                                .into_iter().map(str::to_owned).collect::<Vec<_>>();
                            let (_, argv) = extract_repository(&input).unwrap();
                            let decision = evaluate(&policy, &argv, inspect).unwrap();
                            assert!(decision.read_only, "{input:?}");
                            assert!(!decision.updates_author);
                            assert_eq!(decision.argv, argv);
                        }
                    }
                }
            }
            for command in [
                vec!["squash"], vec!["restore"], vec!["rebase"], vec!["commit", "-m", "msg"],
                vec!["file", "track", "file"], vec!["workspace", "add", "other"],
                vec!["git", "fetch"], vec!["git", "remote", "add", "test", "url"],
                vec!["op", "restore", "@-"], vec!["unknown"], vec!["op"],
            ] {
                for position in 0..=command.len() {
                    let mut argv = command.clone();
                    argv.insert(position, "--at-op=@-");
                    let argv = argv.into_iter().map(str::to_owned).collect::<Vec<_>>();
                    assert!(evaluate(&policy, &argv, inspect).is_err(), "accepted {argv:?}");
                }
            }
            for args in [
                vec!["--at-op"], vec!["log", "--at-op"], vec!["--at-operation=", "log"],
                vec!["log", "--at-op", ""], vec!["--at-op", "--", "log"],
                vec!["log", "--at-op=@", "--config=aliases.x=evil"],
                vec!["--at-op=@", "log", "--tool", "/tmp/tool"],
                vec!["log", "--at-op=@", "--ignore-working-copy"],
                vec!["--at-op=@"], vec!["--at-op=@", "--", "log"],
            ] {
                let argv = args.into_iter().map(str::to_owned).collect::<Vec<_>>();
                assert!(evaluate(&policy, &argv, inspect).is_err(), "accepted {argv:?}");
            }
        }
        // An operand after `--` does not change mutation execution or hooks.
        let argv = ["commit", "-m", "msg", "--", "--at-op=@"].map(str::to_owned);
        let decision = policy.validate(&argv).unwrap();
        assert!(!decision.read_only);
        assert!(decision.updates_author);
        assert_eq!(decision.argv, argv);
        // Inspection permissions remain data-driven, not a new command allowlist.
        let compact = Policy::parse(COMPACT_POLICY).unwrap();
        let argv = ["--at-op=@", "history", "show"].map(str::to_owned);
        assert!(compact.validate(&argv).unwrap().read_only);
        assert!(compact.validate(&["--at-op=@".into(), "log".into()]).is_err());
    }

    #[test]
    fn inspection_accepts_only_observational_commands() {
        let check = |args: &[&str]| validate_inspect(&args.iter().map(|value| (*value).to_owned()).collect::<Vec<_>>()).is_ok();
        assert!(check(&["file", "show", "src/main.rs"]));
        assert!(check(&["workspace", "list"]));
        assert!(check(&["op", "log"]));
        assert!(check(&["op", "log", "--no-graph"]));
        assert!(check(&["op", "show", "@"]));
        assert!(check(&["op", "log", "--at-operation", "@-"]));
        for args in [
            &["op", "restore", "@-"][..], &["file", "track", "src/main.rs"][..], &["file", "untrack", "src/main.rs"][..],
            &["file", "chmod", "+x", "src/main.rs"][..], &["workspace", "add", "other"][..], &["status", "--repository", "/home/codex/src/other"][..],
        ] { assert!(!check(args), "accepted {args:?}"); }
    }
    #[test]
    fn inspection_diagnostics_are_inherited_without_allowing_sibling_mutations() {
        let policy = checked_in_policy().unwrap();
        for args in [
            vec!["evolog", "-p"], vec!["bookmark", "list", "--all-remotes"],
            vec!["tag", "list"], vec!["op", "diff", "--from", "@-", "--to", "@"],
            vec!["sparse", "list"], vec!["root"], vec!["version"], vec!["workspace", "root"],
            vec!["config", "list"], vec!["config", "path", "--repo"],
        ] {
            let argv = args.into_iter().map(str::to_owned).collect::<Vec<_>>();
            for inspect in [true, false] {
                let decision = evaluate(&policy, &argv, inspect).unwrap();
                assert_eq!(decision.read_only, inspect);
                assert!(!decision.updates_author);
                assert_eq!(decision.argv, argv);
            }
        }
        for args in [
            vec!["bookmark", "create", "test"], vec!["tag", "set", "test"],
            vec!["sparse", "set", "src"], vec!["workspace", "add", "other"],
            vec!["config", "set", "user.name", "other"], vec!["git", "remote", "add", "test", "url"],
            vec!["op", "diff", "--operation", "@"], vec!["evolog", "--tool", "/tmp/tool"],
        ] {
            let argv = args.into_iter().map(str::to_owned).collect::<Vec<_>>();
            assert!(policy.validate_inspect(&argv).is_err(), "accepted {argv:?}");
        }
    }

    #[test]
    fn repository_selector_is_extracted_once_without_hiding_other_options() {
        for input in [vec!["-R", "/home/codex/src/other", "status"], vec!["-R/home/codex/src/other", "status"], vec!["--repository", "/home/codex/src/other", "status"], vec!["status", "--repository=/home/codex/src/other"]] {
            let args = input.into_iter().map(str::to_owned).collect::<Vec<_>>();
            let (repo, command) = extract_repository(&args).unwrap();
            assert_eq!(repo.as_deref(), Some("/home/codex/src/other"));
            assert_eq!(command, ["status"]);
        }
        for input in [vec!["-R", "/home/codex/src/one", "-R", "/home/codex/src/two", "status"], vec!["--repository=", "status"], vec!["-R"]] {
            assert!(extract_repository(&input.into_iter().map(str::to_owned).collect::<Vec<_>>()).is_err());
        }
        let (_, command) = extract_repository(&["status", "--", "-R", "/home/codex/src/other"].map(str::to_owned)).unwrap();
        assert!(validate_inspect(&command).is_err());
    }
}
