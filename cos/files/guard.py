"""Dependency guard: may this path be moved or deleted? Verdicts ALLOW, REVIEW, BLOCK.

Ported from Mac Cleanup 3.6, mac-storage-optimization/cleanup36/dependency_guard.py (workspace commit
ca34ac8). That file is unchanged; this copy differs in four ways:
  * a failed or empty-handed lsof is an incomplete scan (REVIEW), not a silent pass;
  * the built-in protected list is generic (this repository is public); machine-specific paths are read
    from <state>/files/protected-paths.txt, and that file being unreadable blocks everything;
  * LaunchAgent values written with ~ or $HOME are expanded before the script behind them is read;
  * no command-line entry point.

Every move or delete is checked against restic source manifests and LaunchAgents (both required: if
unreadable, BLOCK), and against the scripts they run, running processes' working directories, shell
startup files, git worktrees, editor workspaces and history (optional: a failure turns ALLOW into
REVIEW). Secret-named files are never opened. Only path-like tokens are read out of scripts.

Paths are compared NFC-normalised, absolute, with symlinks resolved, ignoring case (APFS default).
"""
from __future__ import annotations

import dataclasses
import glob
import json
import os
import plistlib
import re
import sqlite3
import subprocess
import unicodedata
import urllib.parse
from typing import Iterable, List, Optional

HOME = os.path.expanduser("~")

# Relations between the operated path P and a reference R
EXACT = "EXACT"                    # P == R
ANCESTOR = "ANCESTOR"              # P contains R (moving P moves R)
DESCENDANT = "DESCENDANT"          # P is inside R

# Reference kinds
BACKUP_SOURCE = "BACKUP_SOURCE"
LAUNCH_AGENT = "LAUNCH_AGENT"
SCHEDULED_SCRIPT = "SCHEDULED_SCRIPT"
PROCESS_CWD = "PROCESS_CWD"
SHELL_SCRIPT = "SHELL_SCRIPT"
GIT_WORKTREE = "GIT_WORKTREE"
WORKSPACE_FILE = "WORKSPACE_FILE"
OPENCODE = "OPENCODE"
APP_HISTORY = "APP_HISTORY"        # recent-workspace lists: historical only
PROTECTED = "PROTECTED"

SECRET_NAME = re.compile(r"(^\.env|\.env$|secret|credential|token|\.pem$|\.key$|\.p12$|htpasswd|id_rsa|id_ed25519)", re.I)


class GuardUnavailable(Exception):
    """A required dependency source could not be read: fail closed."""


@dataclasses.dataclass
class Reference:
    kind: str
    path: str            # normalized (NFC, absolute, resolved where possible)
    origin: str          # file[:line] or table where it was found
    historical: bool = False
    uncertain: bool = False


@dataclasses.dataclass
class Finding:
    relation: str
    kind: str
    reference: str
    origin: str
    effect: str          # BLOCK / REVIEW / NOTE


@dataclasses.dataclass
class Decision:
    op: str
    src: str
    dst: Optional[str]
    verdict: str
    reasons: List[str]
    findings: List[Finding]
    warnings: List[str]

    def summary(self) -> str:
        head = f"{self.verdict}: {self.op} {self.src}" + (f" -> {self.dst}" if self.dst else "")
        return head + "".join(f"\n  - {r}" for r in self.reasons)

    def register_text(self) -> str:
        if self.verdict == "ALLOW":
            return "PASS" + (f" ({len(self.findings)} notes)" if self.findings else "")
        return f"{self.verdict}:" + "; ".join(self.reasons)[:400]


@dataclasses.dataclass
class GuardConfig:
    home: str = HOME
    restic_etc: str = os.path.join(HOME, ".local/share/restic-nas/etc")
    restic_bin: str = os.path.join(HOME, ".local/share/restic-nas/bin")
    launch_agents: str = os.path.join(HOME, "Library/LaunchAgents")
    projects: str = os.path.join(HOME, "Projects")
    shell_files: tuple = (".zshrc", ".zprofile", ".zshenv", ".bash_profile", ".bashrc", ".profile")
    home_bin: str = os.path.join(HOME, "bin")
    opencode_db: str = os.path.join(HOME, ".local/share/opencode/opencode.db")
    app_workspace_dirs: tuple = (
        os.path.join(HOME, "Library/Application Support/Cursor/User/workspaceStorage"),
        os.path.join(HOME, "Library/Application Support/Code/User/workspaceStorage"),
    )
    protected: tuple = (
        # secrets and keys
        os.path.join(HOME, ".ssh"),
        os.path.join(HOME, ".gnupg"),
        os.path.join(HOME, "Library/Keychains"),
        # other apps' internals: never touched
        os.path.join(HOME, "Pictures/Photos Library.photoslibrary"),
        os.path.join(HOME, "Library/Messages"),
        os.path.join(HOME, "Library/Mail"),
        # backup machinery and model store
        os.path.join(HOME, ".local/share/restic-nas"),
        os.path.join(HOME, ".config/restic-nas"),
        os.path.join(HOME, ".ollama"),
    )
    extra_protected_file: Optional[str] = None   # one path per line; # starts a comment
    scan_processes: bool = True
    lsof: str = "/usr/sbin/lsof"
    worktree_scan_depth: int = 2       # ~/Projects/<repo>/.git/worktrees/*/gitdir
    nested_git_scan_limit: int = 20000  # entries walked inside a path being moved


# --------------------------------------------------------------------------- normalization

def norm(p: str, home: str = HOME, resolve: bool = True) -> str:
    """NFC, ~/$HOME expansion, absolute, resolved symlinks (when they exist)."""
    p = unicodedata.normalize("NFC", p.strip())
    for tok in ("${HOME}", "$HOME"):
        if p.startswith(tok):
            p = home + p[len(tok):]
    if p == "~" or p.startswith("~/"):
        p = home + p[1:]
    p = os.path.abspath(p)
    if resolve:
        p = _resolve_existing_prefix(p)
    return unicodedata.normalize("NFC", p.rstrip("/") or "/")


def _resolve_existing_prefix(p: str) -> str:
    """realpath of the longest existing prefix, then re-append the rest."""
    rest = []
    cur = p
    while cur and not os.path.lexists(cur):
        cur, tail = os.path.split(cur)
        rest.append(tail)
        if cur == "/":
            break
    base = os.path.realpath(cur) if cur else "/"
    return os.path.join(base, *reversed(rest)) if rest else base


def key(p: str) -> str:
    return p.casefold()


def relation(p: str, r: str) -> Optional[str]:
    kp, kr = key(p), key(r)
    if kp == kr:
        return EXACT
    if kr.startswith(kp.rstrip("/") + "/"):
        return ANCESTOR
    if kp.startswith(kr.rstrip("/") + "/"):
        return DESCENDANT
    return None


def _is_secret_file(path: str) -> bool:
    return bool(SECRET_NAME.search(os.path.basename(path)))


# --------------------------------------------------------------------------- collectors

class Guard:
    def __init__(self, cfg: Optional[GuardConfig] = None):
        self.cfg = cfg or GuardConfig()
        self.refs: List[Reference] = []
        self.warnings: List[str] = []
        self.loaded = False

    # ---- required sources (fail closed) ------------------------------------
    def _load_manifests(self):
        etc = self.cfg.restic_etc
        if not os.path.isdir(etc) or not os.access(etc, os.R_OK | os.X_OK):
            raise GuardUnavailable(f"restic manifest directory unreadable: {etc}")
        manifests = sorted(glob.glob(os.path.join(etc, "*-paths.txt")))
        if not manifests:
            raise GuardUnavailable(f"no *-paths.txt manifests in {etc}")
        for m in manifests:
            try:
                with open(m, encoding="utf-8") as f:
                    lines = f.read().splitlines()
            except (OSError, UnicodeDecodeError) as e:
                raise GuardUnavailable(f"manifest unreadable: {m}: {type(e).__name__}")
            for i, line in enumerate(lines, 1):
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                self.refs.append(Reference(BACKUP_SOURCE, norm(s, self.cfg.home), f"{m}:{i}"))

    def _load_launch_agents(self):
        d = self.cfg.launch_agents
        if not os.path.isdir(d) or not os.access(d, os.R_OK | os.X_OK):
            raise GuardUnavailable(f"LaunchAgents directory unreadable: {d}")
        for p in sorted(glob.glob(os.path.join(d, "*.plist"))):
            try:
                with open(p, "rb") as f:
                    pl = plistlib.load(f)
            except Exception as e:  # corrupt or unreadable plist: cannot know its deps
                raise GuardUnavailable(f"LaunchAgent unreadable: {p}: {type(e).__name__}")
            vals = []
            for k in ("Program", "WorkingDirectory", "StandardOutPath", "StandardErrorPath", "RootDirectory"):
                if isinstance(pl.get(k), str):
                    vals.append(pl[k])
            for k in ("ProgramArguments", "WatchPaths", "QueueDirectories"):
                if isinstance(pl.get(k), list):
                    vals += [v for v in pl[k] if isinstance(v, str)]
            env = pl.get("EnvironmentVariables")
            if isinstance(env, dict):
                vals += [v for v in env.values() if isinstance(v, str)]
            for v in vals:
                for tok in self._path_tokens(v, whole=True):
                    self.refs.append(Reference(LAUNCH_AGENT, norm(tok, self.cfg.home), os.path.basename(p)))
                    tok = norm(tok, self.cfg.home, resolve=False)
                    if os.path.isfile(tok) and tok.endswith((".sh", ".py", ".zsh", ".bash")) or \
                            (os.path.isfile(tok) and os.access(tok, os.X_OK) and not tok.startswith(("/bin/", "/usr/"))):
                        self._scan_script(tok, SCHEDULED_SCRIPT)

    # ---- optional sources (failure downgrades ALLOW to REVIEW) ---------------
    def _scan_script(self, path: str, kind: str):
        if _is_secret_file(path):
            return
        try:
            if os.path.getsize(path) > 1_000_000:
                return
            with open(path, encoding="utf-8", errors="ignore") as f:
                for i, line in enumerate(f, 1):
                    for tok in self._path_tokens(line):
                        for h in ("${HOME}", "$HOME"):
                            if tok.startswith(h):
                                tok = self.cfg.home + tok[len(h):]
                        if tok == "~" or tok.startswith("~/"):
                            tok = self.cfg.home + tok[1:]
                        uncertain = bool(re.search(r"[$*?\[{`]", tok))
                        tok_clean = re.split(r"[$*?\[{`]", tok)[0].rstrip("/") if uncertain else tok
                        p = norm(tok_clean, self.cfg.home)
                        if key(p).startswith(key(self.cfg.home) + "/"):  # never the bare home directory
                            self.refs.append(Reference(kind, p, f"{path}:{i}", uncertain=uncertain))
        except OSError as e:
            self.warnings.append(f"script unreadable: {path}: {type(e).__name__}")

    def _path_tokens(self, text: str, whole: bool = False) -> Iterable[str]:
        if whole and (text.startswith(("/", "~", "$HOME"))):
            yield text
            return
        if not hasattr(self, "_tok_re"):
            prefixes = [r"~", r"\$HOME", r"\$\{HOME\}", r"/Users/[^/\s\"']+", re.escape(self.cfg.home)]
            self._tok_re = re.compile(r"""(?:(?<=["'\s=:(])|^)((?:%s)/[^\s"'`;|&<>)]*)""" % "|".join(prefixes))
        for m in self._tok_re.finditer(text):
            yield m.group(1).rstrip(".,")

    def _load_scripts(self):
        for p in sorted(glob.glob(os.path.join(self.cfg.restic_bin, "*.sh"))):
            self._scan_script(p, SCHEDULED_SCRIPT)
        for name in self.cfg.shell_files:
            p = os.path.join(self.cfg.home, name)
            if os.path.isfile(p):
                self._scan_script(p, SHELL_SCRIPT)
        if os.path.isdir(self.cfg.home_bin):
            for p in sorted(glob.glob(os.path.join(self.cfg.home_bin, "*"))):
                if os.path.isfile(p):
                    self._scan_script(p, SHELL_SCRIPT)

    def _load_process_cwds(self):
        if not self.cfg.scan_processes:
            return
        try:
            res = subprocess.run([self.cfg.lsof, "-a", "-d", "cwd", "-u", str(os.getuid()), "-Fn"],
                                 capture_output=True, text=True, timeout=30)
        except Exception as e:
            self.warnings.append(f"process cwd scan failed: {type(e).__name__}")
            return
        lines = res.stdout.splitlines()
        # lsof exits 1 for harmless reasons while still listing; with nothing listed it told us nothing.
        if not any(line.startswith("n/") for line in lines):
            self.warnings.append(f"process cwd scan listed nothing (exit {res.returncode})")
            return
        for line in lines:
            if line.startswith("n/") and line[1:] not in ("/", self.cfg.home):
                self.refs.append(Reference(PROCESS_CWD, norm(line[1:], self.cfg.home), "lsof cwd"))

    def _load_git_worktrees(self):
        root = self.cfg.projects
        if not os.path.isdir(root):
            return
        pats = [os.path.join(root, *(["*"] * d), ".git", "worktrees", "*", "gitdir")
                for d in range(1, self.cfg.worktree_scan_depth + 1)]
        for pat in pats:
            for gd in glob.glob(pat):
                try:
                    target = open(gd, encoding="utf-8").read().strip()
                except OSError as e:
                    self.warnings.append(f"gitdir unreadable: {gd}: {type(e).__name__}")
                    continue
                wt = os.path.dirname(target) if target.endswith("/.git") else target
                self.refs.append(Reference(GIT_WORKTREE, norm(wt, self.cfg.home), gd))
                # the main repository the worktree depends on
                main = gd.split("/.git/worktrees/")[0]
                self.refs.append(Reference(GIT_WORKTREE, norm(main, self.cfg.home), f"{gd} (main repo)"))

    def _load_workspace_files(self):
        root = self.cfg.projects
        if not os.path.isdir(root):
            return
        for depth in range(1, 4):
            for ws in glob.glob(os.path.join(root, *(["*"] * (depth - 1)), "*.code-workspace")):
                try:
                    txt = open(ws, encoding="utf-8").read()
                    data = json.loads(re.sub(r"//.*", "", txt))
                except Exception as e:
                    self.warnings.append(f"workspace unreadable: {ws}: {type(e).__name__}")
                    continue
                for fo in data.get("folders", []):
                    p = fo.get("path") if isinstance(fo, dict) else None
                    if p:
                        p = p if os.path.isabs(p) or p.startswith("~") else os.path.join(os.path.dirname(ws), p)
                        self.refs.append(Reference(WORKSPACE_FILE, norm(p, self.cfg.home), ws))

    def _load_opencode(self):
        db = self.cfg.opencode_db
        if not os.path.exists(db):
            return
        try:
            con = sqlite3.connect(f"file:{urllib.parse.quote(db)}?mode=ro&immutable=1", uri=True, timeout=2)
            rows = []
            for sql in ("select worktree from project", "select directory from worktree",
                        "select directory from project_directory"):
                try:
                    rows += [(r[0], sql.split()[-1]) for r in con.execute(sql) if r[0]]
                except sqlite3.Error:
                    pass
            con.close()
        except sqlite3.Error as e:
            self.warnings.append(f"opencode db unreadable: {type(e).__name__}")
            return
        for p, table in rows:
            if p.startswith("/"):
                self.refs.append(Reference(OPENCODE, norm(p, self.cfg.home), f"opencode.db:{table}"))

    def _load_app_history(self):
        for d in self.cfg.app_workspace_dirs:
            for wj in glob.glob(os.path.join(d, "*", "workspace.json")):
                try:
                    data = json.load(open(wj, encoding="utf-8"))
                except Exception:
                    continue
                uri = data.get("folder") or data.get("workspace") or ""
                if uri.startswith("file://"):
                    p = urllib.parse.unquote(urllib.parse.urlparse(uri).path)
                    self.refs.append(Reference(APP_HISTORY, norm(p, self.cfg.home), wj, historical=True))

    def _extra_protected(self) -> List[str]:
        """Owner's own protected paths. Absent is fine; present but unreadable is not."""
        path = self.cfg.extra_protected_file
        if not path or not os.path.lexists(path):
            return []
        try:
            with open(path, encoding="utf-8") as f:
                lines = [line.strip() for line in f.read().splitlines()]
        except (OSError, UnicodeDecodeError) as e:
            raise GuardUnavailable(f"protected-paths file unreadable: {path}: {type(e).__name__}")
        return [line for line in lines if line and not line.startswith("#")]

    def load(self) -> "Guard":
        self.refs, self.warnings = [], []
        self._load_manifests()        # required
        self._load_launch_agents()    # required
        for fn in (self._load_scripts, self._load_process_cwds, self._load_git_worktrees,
                   self._load_workspace_files, self._load_opencode, self._load_app_history):
            try:
                fn()
            except Exception as e:  # optional source failed: recorded, forces REVIEW
                self.warnings.append(f"{fn.__name__} failed: {type(e).__name__}: {e}")
        # References to "/" or the bare home directory say nothing specific (a job
        # whose WorkingDirectory is ~, an OpenCode project opened at /). They would
        # put every path in REVIEW, so they are dropped. Backup sources are kept.
        too_broad = {key("/"), key(self.cfg.home), key(os.path.dirname(self.cfg.home))}
        self.refs = [r for r in self.refs if r.kind == BACKUP_SOURCE or key(r.path) not in too_broad]
        for p in (*self.cfg.protected, *self._extra_protected()):
            self.refs.append(Reference(PROTECTED, norm(p, self.cfg.home), "protected"))
        self.loaded = True
        return self

    # ---- evaluation -----------------------------------------------------------------
    def backup_roots(self) -> List[str]:
        return [r.path for r in self.refs if r.kind == BACKUP_SOURCE]

    def _covered_by(self, p: str, roots: List[str]) -> List[str]:
        return [r for r in roots if relation(p, r) in (EXACT, DESCENDANT)]

    def _symlink_components(self, path: str) -> Optional[str]:
        """First symlinked directory component of path's parent inside $HOME, if any."""
        absp = os.path.abspath(unicodedata.normalize("NFC", path))
        parent = os.path.dirname(absp)
        if not (parent + "/").startswith(self.cfg.home + "/"):
            return None
        cur = self.cfg.home
        for part in os.path.relpath(parent, self.cfg.home).split(os.sep):
            if part in ("", "."):
                continue
            cur = os.path.join(cur, part)
            if os.path.islink(cur):
                return cur
        return None

    def _nested_git(self, path: str) -> List[str]:
        """.git files (linked worktrees) or repos with linked worktrees inside path."""
        hits, n = [], 0
        if not os.path.isdir(path) or os.path.islink(path):
            return hits
        for dp, dns, fns in os.walk(path):
            n += len(dns) + len(fns)
            if n > self.cfg.nested_git_scan_limit:
                hits.append(f"{path}: too large to scan for nested worktrees (>{self.cfg.nested_git_scan_limit} entries)")
                break
            if ".git" in fns:
                hits.append(f"linked worktree {dp} (.git file)")
            if ".git" in dns:
                wt = os.path.join(dp, ".git", "worktrees")
                if os.path.isdir(wt) and os.listdir(wt):
                    hits.append(f"repository {dp} has {len(os.listdir(wt))} linked worktree(s)")
            dns[:] = [d for d in dns if d not in (".git", "node_modules", ".venv", "target", "DerivedData")]
        return hits

    def protects(self, path: str) -> list[str]:
        """For a path that does not exist yet: why the protected list forbids it, or nothing."""
        if not self.loaded:
            try:
                self.load()
            except GuardUnavailable as e:
                return [f"UNKNOWN_DEPENDENCY_STATE: {e}"]
        wanted = norm(path, self.cfg.home)
        return ["PROTECTED: the path is on the protected list" for r in self.refs
                if r.kind == PROTECTED and relation(wanted, r.path) in ("EXACT", "DESCENDANT")][:1]

    def check(self, op: str, src: str, dst: Optional[str] = None) -> Decision:
        if not self.loaded:
            try:
                self.load()
            except GuardUnavailable as e:
                return Decision(op, src, dst, "BLOCK", [f"UNKNOWN_DEPENDENCY_STATE: {e}"], [], [])
        reasons, findings, verdict = [], [], "ALLOW"

        def escalate(v, why):
            nonlocal verdict
            order = {"ALLOW": 0, "REVIEW": 1, "BLOCK": 2}
            if order[v] > order[verdict]:
                verdict = v
            reasons.append(why)

        raw_src = src
        if not os.path.lexists(raw_src):
            return Decision(op, src, dst, "BLOCK", ["SOURCE_MISSING: source does not exist"], [], self.warnings)
        sym = self._symlink_components(raw_src)
        if sym:
            escalate("BLOCK", f"UNSAFE_SYMLINK_TRAVERSAL: parent component {sym} is a symlink")
        # the object itself: a symlink is evaluated by its own location, not its target
        s = norm(os.path.join(os.path.dirname(raw_src), os.path.basename(raw_src.rstrip("/"))), self.cfg.home) \
            if not os.path.islink(raw_src) else \
            os.path.join(norm(os.path.dirname(os.path.abspath(raw_src)), self.cfg.home), os.path.basename(raw_src))
        d = None
        if op == "move":
            if not dst:
                return Decision(op, src, dst, "BLOCK", ["NO_DESTINATION"], [], self.warnings)
            if self._symlink_components(dst):
                escalate("BLOCK", f"UNSAFE_SYMLINK_TRAVERSAL: destination parent {self._symlink_components(dst)} is a symlink")
            d = norm(dst, self.cfg.home)
            if key(d) == key(s):
                escalate("BLOCK", "SOURCE_EQUALS_DESTINATION")
            elif relation(d, s) == DESCENDANT:
                escalate("BLOCK", "DESTINATION_INSIDE_SOURCE")
            if os.path.lexists(dst):
                escalate("REVIEW", "NAME_COLLISION: destination already exists (no automatic __dupN rename)")
        elif op != "delete":
            return Decision(op, src, dst, "BLOCK", [f"UNKNOWN_OPERATION {op}"], [], self.warnings)

        roots = self.backup_roots()
        for ref in self.refs:
            rel = relation(s, ref.path)
            if rel is None:
                continue
            effect = "NOTE"
            if ref.kind == PROTECTED:
                effect = "BLOCK"
                escalate("BLOCK", f"PROTECTED_PATH {rel}: {ref.path}")
            elif ref.kind == BACKUP_SOURCE:
                if rel in (EXACT, ANCESTOR):
                    effect = "BLOCK"
                    escalate("BLOCK", f"BACKUP_SOURCE_{rel}: {ref.path} ({ref.origin}) — update the manifest first")
                elif op == "move" and d is not None:
                    if key(d).startswith(key(ref.path) + "/"):
                        effect = "NOTE"   # stays inside the same recursively backed-up root
                    elif self._covered_by(d, roots):
                        effect = "NOTE"   # moves into another covered root
                    else:
                        effect = "REVIEW"
                        escalate("REVIEW", f"COVERAGE_CHANGE: leaves backup source {ref.path} for an uncovered location")
            elif ref.historical:
                effect = "NOTE"
            elif ref.uncertain:
                effect = "REVIEW"
                escalate("REVIEW", f"UNCERTAIN_REFERENCE {rel} {ref.kind}: {ref.path} ({ref.origin})")
            else:
                if rel in (EXACT, ANCESTOR):
                    effect = "BLOCK"
                    escalate("BLOCK", f"{ref.kind}_{rel}: {ref.path} ({ref.origin})")
                elif ref.kind in (PROCESS_CWD,) and rel == DESCENDANT:
                    effect = "NOTE"
                elif rel == DESCENDANT and ref.kind in (LAUNCH_AGENT, SCHEDULED_SCRIPT, GIT_WORKTREE,
                                                        WORKSPACE_FILE, OPENCODE):
                    stays = op == "move" and d is not None and key(d).startswith(key(ref.path) + "/")
                    if not stays and os.path.isdir(ref.path):
                        effect = "REVIEW"
                        escalate("REVIEW", f"INSIDE_{ref.kind}: {ref.path} ({ref.origin}) — project dependency must be evaluated")
            findings.append(Finding(rel, ref.kind, ref.path, ref.origin, effect))

        for hit in self._nested_git(raw_src):
            escalate("BLOCK", f"GIT_WORKTREE_LINK: {hit} — use git worktree move/remove")

        if self.warnings and verdict == "ALLOW":
            escalate("REVIEW", f"INCOMPLETE_DEPENDENCY_SCAN: {len(self.warnings)} optional source(s) unreadable")
        return Decision(op, src, dst, verdict, reasons, findings, list(self.warnings))

    def validate_manifests_exist(self) -> List[str]:
        """Backup source paths that do not exist right now (post-batch check)."""
        return [r.path + f" ({r.origin})" for r in self.refs if r.kind == BACKUP_SOURCE and not os.path.isdir(r.path)]
