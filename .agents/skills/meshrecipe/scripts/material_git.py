"""Git plumbing for material snapshots. No checkout, filters, or repository scripts."""
from base64 import b64encode
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

import sources
from material_format import MAX_IMAGE_BYTES
from sources import _require


def _environment(repo, local):
    # Ignore inherited Git directories, tracing, URL rewrites, helpers and hooks.
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("GIT_", "GH_", "GITHUB_", "GCM_", "SSH_ASKPASS"))}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
               GIT_ALLOW_PROTOCOL="file" if local else "https")
    config = {"core.hooksPath": "/dev/null", "http.followRedirects": "false",
              "user.name": "MeshRecipe", "user.email": "noreply@meshrecipe.invalid"}
    if not local:
        token = sources._token(repo)
        if token:
            basic = b64encode(("x-access-token:" + token).encode()).decode()
            config["http.https://github.com/.extraHeader"] = "Authorization: Basic " + basic
    env["GIT_CONFIG_COUNT"] = str(len(config))
    for i, (key, value) in enumerate(config.items()):
        env[f"GIT_CONFIG_KEY_{i}"] = key
        env[f"GIT_CONFIG_VALUE_{i}"] = value
    return env


def _path(name):
    _require(isinstance(name, str) and name.startswith("materials/") and
             not re.search(r'[\x00-\x1f\x7f\\:*?"<>|]', name) and
             all(p and not p.endswith((" ", ".")) and p.casefold() != ".git" and
                 not sources.DEVICE.fullmatch(p.split(".")[0]) for p in name.split("/")),
             "잘못된 재질 파일 경로입니다.")


class Snapshot:
    """Read one branch tip. A publish leaves this snapshot pinned to its original commit."""

    def __init__(self, repo, ref="main"):
        self.repo = sources._repository(os.fspath(repo))
        self.local = Path(self.repo).is_absolute()
        sources._ref(ref)
        _require(not ref.startswith("refs/") and not sources.SHA.fullmatch(ref.lower()) and ref != "HEAD",
                 "커밋이나 전체 ref 대신 브랜치 이름을 지정하세요.")
        self.ref = ref
        self.branch = "refs/heads/" + ref

    def _git(self, *args, data=b""):
        try:
            return subprocess.run(["git", *args], cwd=self._temp.name, env=self._env, input=data,
                                  capture_output=True, check=True, timeout=180).stdout
        except (OSError, subprocess.SubprocessError):
            # Remote output can contain credentials or untrusted text.
            if args[0] == "push":
                raise OSError("재질 전송 실패. 원격 브랜치 변경 여부와 쓰기 권한을 확인하세요.") from None
            action = args[2] if args[0] in ("-c", "--git-dir") else args[0]
            raise OSError(f"Git {action} 실패. Git 설치, 저장소와 브랜치, 읽기 권한을 확인하세요.") from None

    def __enter__(self):
        self._temp = TemporaryDirectory(prefix="meshrecipe-git-")
        try:
            self._env = _environment(self.repo, self.local)
            if self.local:
                # A local transport may otherwise silently fall back to a sibling <path>.git.
                root = Path(self.repo)
                gitdir = root / ".git" if (root / ".git").exists() else root
                bare = self._git("--git-dir", str(gitdir), "rev-parse", "--is-bare-repository")
                self._bare = gitdir == root and bare.strip() == b"true"
            self._git("init", "--bare", "--template=", "--object-format=sha1")
            url = self.repo if self.local else f"https://github.com/{self.repo}.git"
            self._git("remote", "add", "origin", url)
            self._git("fetch", "--no-tags", "--no-recurse-submodules", "--depth=1",
                      "--filter=blob:none", "origin", self.branch)
            # FETCH_HEAD alone can resolve a tag or a nested branch when the requested branch is absent.
            tracking = "refs/remotes/origin/" + self.ref
            self.revision = self._git("show-ref", "--verify", "--hash", tracking).decode().strip()
            _require(sources.SHA.fullmatch(self.revision), "Git 커밋 SHA를 확인하세요.")
            self.files = {}
            entries = self._git("ls-tree", "-r", "-z", self.revision, "--", "materials")
            for row in entries.split(b"\0")[:-1]:
                meta, name = row.decode().split("\t", 1)
                mode, kind, oid = meta.split()
                _require(mode in ("100644", "100755") and kind == "blob" and sources.SHA.fullmatch(oid),
                         "재질 저장소에 링크나 하위 모듈이 있습니다.")
                _path(name)
                _require(name not in self.files, "재질 저장소에 중복 파일 경로가 있습니다.")
                self.files[name] = oid
            return self
        except BaseException:
            self.__exit__()
            raise

    def __exit__(self, *exc):
        self._env = None
        self._temp.cleanup()

    def _oid(self, path):
        _require(path in self.files, "이 커밋에 재질 파일이 없습니다.")
        return self.files[path]

    def prefetch(self, paths):
        """Batch only selected, already listed blobs using Git's lazy-fetch negotiation."""
        ids = {self._oid(path) for path in paths}
        if ids:
            self._git("-c", "fetch.negotiationAlgorithm=noop", "fetch", "--no-write-fetch-head",
                      "--no-tags", "--no-recurse-submodules", "--filter=blob:none", "--stdin",
                      "origin", data=("\n".join(sorted(ids)) + "\n").encode())

    def read(self, path, limit):
        oid = self._oid(path)
        size = int(self._git("cat-file", "-s", oid))
        _require(size <= limit, f"재질 파일 크기 제한을 넘었습니다  {path}")
        raw = self._git("cat-file", "blob", oid)
        _require(len(raw) == size, "재질 파일 길이가 다릅니다.")
        return raw

    def publish(self, files):
        _require(files, "전송할 재질 파일이 없습니다.")
        if self.local:
            _require(self._bare, "로컬 전송에는 별도의 bare Git 저장소를 지정하세요.")
        for name in files:
            _path(name)
            _require(name not in self.files or name == "materials/catalog.json",
                     f"등록된 재질 파일은 교체할 수 없습니다  {name}")
        roots = self._git("ls-tree", "--name-only", "-z", self.revision).split(b"\0")
        _require(all(n == b"materials" or n.lower().rstrip(b" .") != b"materials" for n in roots),
                 "기존 경로와 materials 폴더 이름이 겹칩니다.")
        paths = self.files.keys() | files.keys()
        names = {name.casefold() for name in paths}
        _require(len(names) == len(paths), "대소문자만 다른 재질 파일 경로가 있습니다.")
        for name in names:
            parent = name.rsplit("/", 1)[0]
            while "/" in parent:
                _require(parent not in names, "재질 파일과 폴더 경로가 겹칩니다.")
                parent = parent.rsplit("/", 1)[0]

        self._git("read-tree", self.revision)
        entries = bytearray()
        for name, raw in files.items():
            if isinstance(raw, Path):
                sources._check_link(raw)
                raw = sources._local(raw, MAX_IMAGE_BYTES)
            _require(isinstance(raw, bytes), "재질 파일 원본 바이트가 필요합니다.")
            if name.startswith("materials/images/"):
                _require(name == "materials/images/" + sha256(raw).hexdigest(), "이미지 SHA-256 불일치")
            oid = self._git("hash-object", "-w", "--no-filters", "--stdin", data=raw).strip()
            entries.extend(b"100644 blob " + oid + b"\t" + name.encode() + b"\0")
        self._git("update-index", "-z", "--index-info", data=bytes(entries))
        tree = self._git("write-tree", "--missing-ok").decode().strip()
        child = self._git("commit-tree", tree, "-p", self.revision, "-m", "Sync MeshRecipe materials").decode().strip()
        options = []
        if self.local:
            # The lease checks a commit, not whether a symbolic ref forwards the write to another branch.
            target = self._git("--git-dir", self.repo, "for-each-ref", "--format=%(symref)", self.branch)
            _require(not target.strip(), "다른 브랜치를 가리키는 참조에는 전송할 수 없습니다.")
            # The local Git transport starts receive-pack with a separate config.
            options.append("--receive-pack=git -c core.hooksPath=/dev/null -c receive.denyCurrentBranch=refuse "
                           "-c receive.autogc=false receive-pack")
        # An exact lease and a single pinned parent permit only this fast-forward.
        self._git("push", *options, f"--force-with-lease={self.branch}:{self.revision}",
                  "origin", f"{child}:{self.branch}")
        return child
