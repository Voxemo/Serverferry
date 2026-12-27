"""What the Git tab makes of git's output. The scripts themselves run in test_git_lab.py."""

import base64

import pytest

from app.schemas import ErrorCode, GitRepo
from app.services import git_parse, git_shell, git_state, git_text
from app.services.git_send import push_error, rejection
from app.services.git_service import pattern

TOKEN = "ghp_FAKEfake1234567890"
A, B, C, D = (letter * 40 for letter in "abcd")

# --- logins ---


@pytest.mark.parametrize("address, shown", [
    ("https://github.test/acme/app.git", "https://github.test/acme/app.git"),
    (f"https://user:{TOKEN}@github.test/acme/app.git", "https://github.test/acme/app.git"),
    (f"https://{TOKEN}@github.test/acme/app.git", "https://github.test/acme/app.git"),
    (f"https://user:{TOKEN}@github.test:8443/a.git", "https://github.test:8443/a.git"),
    (f"https://user:p@{TOKEN}@github.test/a.git", "https://github.test/a.git"),
    (f"https://user:pa/{TOKEN}@github.test/a.git", "https://github.test/a.git"),
    (f"https://user:pa?{TOKEN}#x@github.test/a.git", "https://github.test/a.git"),
    (f"https://github.test/a.git?private_token={TOKEN}", "https://github.test/a.git"),
    (f"https://github.test:443/a.git?t={TOKEN}&mail=a@b", "https://github.test:443/a.git"),
    ("https://[::1]:3000/@scope/a.git", "https://[::1]:3000/@scope/a.git"),
    ("ssh://git@github.test:22/a.git", "ssh://github.test:22/a.git"),
    ("git@github.test:acme/app.git", "git@github.test:acme/app.git"),
    (f"user:{TOKEN}@github.test:acme/app.git", "github.test:acme/app.git"),
    ("/srv/git/app.git", "/srv/git/app.git"),
])
def test_clean(address, shown):
    assert git_text.clean(address) == shown
    said = git_text.clean(f"fatal: unable to access '{address}': refused\nremote: see {address}")
    assert said == f"fatal: unable to access '{shown}': refused\nremote: see {shown}"


def test_known_secrets_are_found_anywhere():
    say = git_text.cleaner([f"https://bot:{TOKEN}@h/x", "https://u:a%2Fb%40c%3Dd@h/x", "https://deploy:x@h/", "/srv/x"],
                           ["Authorization: Basic Zm9vOmJhcg=="])
    assert say(f"hook: {TOKEN} a/b@c=d a%2Fb%40c%3Dd Zm9vOmJhcg==") == "hook: *** *** *** ***"
    assert say("/home/deploy/x") == "/home/deploy/x"
    assert TOKEN not in git_text.clean(f"Authorization: Bearer {TOKEN}")


# --- secrets by name ---


@pytest.mark.parametrize("path", [".env", "a/.env.production", "prod.env", ".env.bak.20240101_000000", ".ENV", ".envrc",
                                  "x/id_rsa", "id_ed25519", "tls/server.key", "privkey1.pem", "my-key.pem", "a.p12", "a.jks",
                                  "db.kdbx", ".netrc", ".git-credentials", ".docker/config.json", "x/.aws/credentials"])
def test_secret_names(path):
    assert git_text.secret_name(path)


@pytest.mark.parametrize("path", [".env.example", ".env.sample", "example.env", ".env.dist", ".env.production.template",
                                  "id_rsa.pub", "cert.pem", "environment.ts", "keys.py", "config.json", "monkey.txt", "env"])
def test_harmless_names(path):
    assert git_text.secret_name(path) is None


# --- errors ---


@pytest.mark.parametrize("text, words", [
    ("git@h: Permission denied (publickey).\nfatal: Could not read from remote repository.", "did not accept the SSH key"),
    ("No ED25519 host key is known for h and you have requested strict checking.\nHost key verification failed.",
     "never connected"),
    ("@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @\nHost key verification failed.", "another identity"),
    ("ssh: Could not resolve hostname h: Name or service not known\nfatal: Could not read from remote", "could not reach"),
    ("fatal: unable to access 'https://h/not found/': Failed to connect to h port 443", "could not reach"),
    ("fatal: could not read Username for 'https://h': terminal prompts disabled", "asks for a login"),
    ("fatal: could not read Password for 'https://u@h': No such device or address", "asks for a login"),
    ("remote: Invalid username or password.\nfatal: Authentication failed for 'https://h/'", "refused the login"),
    ("ERROR: Repository not found.\nfatal: Could not read from remote repository.", "was not found"),
    ("fatal: repository 'https://h/a.git/' not found", "was not found"),
    ("fatal: '/x' does not appear to be a git repository", "was not found"),
    ("error: cannot run ssh: No such file or directory", "not installed"),
    ("sh: 1: ssh: not found", "not installed"),
    ("fatal: couldn't find remote ref refs/heads/x", "does not have this branch"),
    ("fatal: unable to access 'https://h/': SSL certificate problem: certificate has expired", "certificate"),
    ("fatal: unable to access 'https://h/': The requested URL returned error: 500", "answered with an error"),
    ("fatal: unable to access 'https://h/': The requested URL returned error: 503 Service Unavailable", "answered with an error"),
    ("fatal: unable to access 'https://h/': Received HTTP code 407 from proxy after CONNECT", "proxy"),
    ("something new", "could not fetch"),
])
def test_explain_remote(text, words):
    error = git_text.explain_remote(text, 128, "git@h:a.git", "/srv/app", "deploy")
    assert words in error.info.message
    assert error.info.code == ErrorCode.git_no_access
    assert "\u2014" not in error.info.message + (error.info.hint or "")


def test_explain_says_what_to_do():
    def hint(text, address="ssh://git@h:2222/a.git", path="/srv/my app"):
        return git_text.explain_remote(text, 128, address, path, "deploy").info.hint
    assert hint("Host key verification failed.").endswith("sudo -u deploy ssh -T -p 2222 git@h")
    for text in ("error: insufficient permission for adding an object to repository database .git/objects",
                 "error: cannot open '.git/FETCH_HEAD': Permission denied",
                 "error: cannot lock ref 'refs/remotes/origin/x': Unable to create '/x/.git/refs/x.lock': Permission denied"):
        assert "chown -R deploy: '/srv/my app/.git'" in hint(text)
    assert "Make space" in hint("fatal: write error: No space left on device")
    assert git_text.explain_local("remote: error: insufficient permission for adding an object", "/x", "deploy") is None


REPO = GitRepo(path="/srv/app", owner="deploy")


@pytest.mark.parametrize("text, words", [
    ("ERROR: The key you are authenticating with has been marked as read only.\nfatal: Could not read", "not write to it"),
    ("ERROR: Permission to acme/app.git denied to deploy key\nfatal: Could not read", "not write to it"),
    ("remote: Permission to a/b.git denied to c.\nfatal: unable to access 'https://h/': The requested URL returned error: 403",
     "not write to it"),
    ("remote: GitLab: You are not allowed to push code to this project.\nfatal: Could not read", "not write to it"),
    ("git@h: Permission denied (publickey).", "did not accept the SSH key"),
    ("!\tx:refs/heads/main\t[rejected] (fetch first)\nDone", "has commits that are not here"),
    ("!\tx:refs/heads/main\t[rejected] (non-fast-forward)\nDone", "has commits that are not here"),
    ("!\tx:refs/heads/main\t[remote rejected] (unpacker error)\nDone", "not write to it"),
    ("ssh: connect to host h port 22: Connection timed out", "could not reach"),
])
def test_push_errors(text, words):
    assert words in push_error(text, 1, "origin/main", "git@h:a.git", REPO).info.message


def test_the_remotes_own_words():
    text = ("remote: \nremote: GitLab: You are not allowed to push code to protected branches.\nTo h\n"
            "!\tx:refs/heads/main\t[remote rejected] (pre-receive hook declined)\nDone")
    assert push_error(text, 1, "origin/main", "h", REPO) is None
    assert rejection(text) == ("[remote rejected] (pre-receive hook declined)",
                               "GitLab: You are not allowed to push code to protected branches.")


def test_files_in_the_way():
    assert git_text.files_in_the_way(
        "Updating a..b\nerror: Your local changes to the following files would be overwritten by merge:\n\ta b.txt\n\tc\n"
        "Please commit your changes or stash them before you merge.\n"
        "error: The following untracked working tree files would be overwritten by merge:\n\tnew\nAborting") == [
        "a b.txt", "c", "new"]
    assert git_text.files_in_the_way("error: Entry 'a' not uptodate. Cannot merge.\nfatal: Could not reset") == ["a"]
    assert git_text.files_in_the_way("fatal: x") == []


# --- parsing ---


def test_status():
    text = " M a|?? new\nline|R  to|from|UU both|D  gone|?? gone|AM add| T link|?? sub/|".replace("|", "\0")
    assert [(item.path, item.state, item.old) for item in git_parse.status(text)] == [
        ("a", "changed", None), ("new\nline", "untracked", None), ("to", "renamed", "from"), ("both", "conflict", None),
        ("gone", "changed", None), ("add", "added", None), ("link", "changed", None), ("sub/", "untracked", None)]


def test_raw_with_numbers():
    text = "\0".join([f":100644 100644 {A} {B} M", "a\tb", f":100644 100644 {A} {B} R090", "old", "new",
                      f":000000 100644 {A} {B} A", "bin", "1\t2\ta\tb", "3\t0\t", "old", "new", "-\t-\tbin", ""])
    assert git_parse.raw(text) == [
        git_parse.Changed("a\tb", "changed", None, 1, 2), git_parse.Changed("new", "renamed", "old", 3, 0),
        git_parse.Changed("bin", "added")]


def test_commits_survive_odd_text():
    [commit] = git_parse.commits(f"{A}\0aaa\0M\udcff\0{1}\0a\u2028b https://u:{TOKEN}@h/x\0 (HEAD -> refs/heads/a,b, "
                                 "tag: refs/tags/v1, refs/remotes/origin/HEAD, refs/remotes/origin/a,b, refs/stash)\n\n")
    assert commit.author == "M\ufffd"
    assert commit.subject == "a\u2028b https://h/x"
    assert commit.names == ["a,b", "v1", "origin/a,b"]
    assert commit.model_dump_json()


def log(*entries):
    return "".join(f"{old} {new} M <m@x> {number} +0100\t{text}\n" for number, (old, new, text) in enumerate(entries, 1))


def test_reflog_knows_the_branch():
    zero = "0" * 40
    text = log((zero, A, "clone: from h"), (A, B, "pull: Fast-forward"), (B, C, "checkout: moving from main to dev"),
               (C, D, f"checkout: moving from dev to {D}"), (D, B, f"checkout: moving from {D} to main"),
               (B, B, "checkout: moving from main to other"), (B, B, "checkout: moving from other to main"),
               (B, C, f"reset: moving to {C}"), (C, D, "commit (amend): x"))
    assert [(item.sha, item.branch, item.how) for item in git_parse.reflog(text, "main")] == [
        (C, "main", "Before the last commit was changed"), (B, "main", "Before going back to ccccccc"),
        (D, None, "Before switching to main"), (C, "dev", "Before switching to ddddddd"),
        (B, "main", "Before switching to dev"), (A, "main", "Before a pull")]


def test_reflog_of_a_rebase():
    text = log((A, B, "rebase (start): checkout origin/main"), (B, C, "rebase (pick): x"),
               (C, C, "rebase (finish): returning to refs/heads/main"), (C, D, f"merge {D}: Fast-forward"))
    assert [(item.sha, item.how) for item in git_parse.reflog(text, "main")] == [
        (C, "Before a pull"), (A, "Before a rebase")]


def test_going_back_prefers_the_branch_of_now():
    heads = {name: git_state.Head(f"refs/heads/{name}", sha, "", "", "") for name, sha in (("main", B), ("dev", A))}
    text = log((A, B, "pull: Fast-forward"), (B, A, "checkout: moving from main to dev"),
               (A, B, "checkout: moving from dev to main"))
    repo = GitRepo(path="/x", owner="x", branch="main", head=git_parse.commits(f"{B}\0b\0m\x001\0s\0")[0])
    entries = git_parse.reflog(text, "main")
    [(entry, reason)] = git_state._earlier(entries, repo, heads, set())
    assert (entry.sha, entry.branch, reason) == (A, "main", None)
    [(entry, reason)] = git_state._earlier(entries, repo, heads, {A})  # that would lose commits, a switch does not
    assert (entry.branch, reason) == ("dev", None)


def test_hunks():
    head = b"diff --git a/x b/x\nindex 1..2\n--- a/x\n+++ b/x\n"
    assert git_parse.hunks(head + b"@@ -1 +1 @@\n-a\n+\xff\ndiff --git a/y b/y\n@@ -1 +1 @@\n", 1000) == (
        "@@ -1 +1 @@\n-a\n+\ufffd\n", False, False)
    assert git_parse.hunks(b"diff --git a/x b/x\nBinary files a/x and b/x differ\n", 10) == ("", True, False)
    assert git_parse.hunks(head + b"@@ -1 +1 @@\n+aaa\n+bbb\n", 18) == ("@@ -1 +1 @@\n+aaa\n", False, True)
    assert git_parse.hunks(b"", 10) == ("", False, False)


def test_answer():
    def line(name, data):
        return f"@{name} {base64.b64encode(data).decode()}\n"
    found = git_shell.answer("su: warning\n" + line("a", b"x\nexit 1\n\nexit 0") + line("b", b"part") + line("c", b"\nexit 1"))
    assert (found.text("a"), found.code("b"), found.text("b"), found.code("c"), found.code("d")) == (
        "x\nexit 1\n", 124, "", 1, -1)
    assert found.noise == "su: warning"


def test_pattern():
    assert pattern("a[1]*?\\.txt") == "./a\\[1]\\*\\?\\\\.txt"
    assert pattern(":(top)x") == "./:(top)x"
