"""Opt-in, read-only recipe catalogs. Fetch bytes only. Never import repository code."""
from hashlib import sha256
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

LEGACY = ("silbaram/meshrecipe-models", "92c14782e8226ae7a547b922146601733d00fb72")
MIB = 1024 * 1024
CATALOG_LIMIT = 8 * MIB
PACKAGE_LIMIT = 32 * MIB
ID = re.compile(r"[a-z0-9가-힣][a-z0-9가-힣-]{0,63}-v[0-9]{3,}")
DEVICE = re.compile(r"con|prn|aux|nul|(?:com|lpt)[0-9]", re.I)
SHA = re.compile(r"[a-f0-9]{40}")
HASH = re.compile(r"[a-f0-9]{64}")


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, "JSON에 중복 키가 있습니다.")
        result[key] = value
    return result


def _json(raw):
    try:
        value = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
        # Reject non-finite numbers and invalid Unicode before persisting metadata.
        json.dumps(value, allow_nan=False, ensure_ascii=False).encode("utf-8")
        return value
    except (ValueError, RecursionError):
        raise ValueError("올바른 UTF-8 JSON이 아닙니다.") from None


def _alias(alias):
    _require(isinstance(alias, str) and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", alias)
             and alias not in {"local", "verified"} and not DEVICE.fullmatch(alias), "저장소 별칭을 확인하세요.")
    return alias


def _repository(repo):
    _require(isinstance(repo, str) and 0 < len(repo) <= 1024 and not re.search(r"[\x00-\x1f]", repo),
             "저장소 이름을 확인하세요.")
    path = Path(repo)
    if path.is_absolute():
        _require(not str(path).startswith(("//", "\\\\")) and ".." not in path.parts,
                 "로컬 폴더의 절대 경로를 지정하세요.")
        return str(path)
    _require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}", repo)
             and repo.split("/")[1] not in (".", ".."), "GitHub owner/repo 또는 로컬 절대 경로가 필요합니다.")
    return repo.lower()


def _ref(ref):
    _require(isinstance(ref, str) and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}", ref)
             and ".." not in ref and not ref.endswith(".")
             and all(p and not p.startswith(".") and not p.endswith(".lock") for p in ref.split("/")),
             "Git ref를 확인하세요.")


def _check_link(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    _require(not stat.S_ISLNK(info.st_mode) and
             not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
             "저장소와 캐시의 링크는 사용할 수 없습니다.")


def _safe(root, relative):
    """All relative names are validated before use. Reject links, including Windows junctions."""
    path = Path(root)
    _check_link(path)
    for name in relative.split("/"):
        _require(name not in ("", ".", "..") and "\\" not in name and ":" not in name,
                 "잘못된 파일 경로입니다.")
        path /= name
        _check_link(path)
    return path


def _local(path, limit):
    _require(path.is_file() and path.stat().st_size <= limit, f"파일이 없거나 크기 제한을 넘었습니다  {path.name}")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    _require(len(data) <= limit, "파일 크기 제한을 넘었습니다.")
    return data


def _credential(command, stdin=""):
    """Use a noninteractive helper. Neither its output nor the request headers enter logs."""
    try:
        # Keep user logins, without inheriting tracing, repository overrides or an interactive prompt.
        cwd = Path(__file__).resolve().parent
        env = {k: v for k, v in os.environ.items()
               if not k.upper().startswith(("GIT_", "GCM_TRACE", "GH_DEBUG", "SSH_ASKPASS"))}
        env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GH_PROMPT_DISABLED="1",
                   GIT_CEILING_DIRECTORIES=str(cwd.parent))
        result = subprocess.run(command, input=stdin, text=True, encoding="utf-8", capture_output=True,
                                cwd=cwd, env=env, timeout=12)
        return result.stdout.strip() if not result.returncode else ""
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return ""


def _token(repo):
    secret = os.getenv("GH_TOKEN") or os.getenv("GITHUB_TOKEN") or _credential(
        ["gh", "auth", "token", "--hostname", "github.com"])
    if not secret:
        reply = _credential(["git", "-c", "credential.interactive=never", "credential", "fill"],
                            f"protocol=https\nhost=github.com\npath={repo}.git\n\n")
        secret = next((line[9:] for line in reply.splitlines() if line.startswith("password=")), "")
    _require(not secret or re.fullmatch(r"[!-~]+", secret), "GitHub 인증 값을 확인하세요.")
    return secret


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class _GitHub:
    def __init__(self, repo):
        self.repo = repo
        self._secret = None

    def _get(self, resource, media, limit):
        if self._secret is None:
            self._secret = _token(self.repo)
        req = Request(f"https://api.github.com/repos/{self.repo}/{resource}",
                      headers={"Accept": "application/vnd.github." + media,
                               "User-Agent": "MeshRecipe-catalog", "Accept-Encoding": "identity"})
        if self._secret:
            req.add_unredirected_header("Authorization", "Bearer " + self._secret)
        try:
            with build_opener(_NoRedirect).open(req, timeout=20) as response:
                _require(response.status == 200, "GitHub 응답 상태를 확인하세요.")
                data = response.read(limit + 1)
                # A bounded read may return early on a disconnected socket without raising.
                size = response.headers.get("Content-Length")
                if len(data) <= limit and size is not None and len(data) != int(size):
                    raise OSError("GitHub 응답 길이가 다릅니다.")
        except HTTPError as err:
            err.close()
            raise OSError(f"GitHub HTTP {err.code}  저장소와 ref, 읽기 권한을 확인하세요.") from None
        except (OSError, ValueError, HTTPException):
            raise OSError("GitHub 파일을 읽지 못했습니다. 네트워크와 읽기 권한을 확인하세요.") from None
        _require(len(data) <= limit, "GitHub 파일 크기 제한을 넘었습니다.")
        return data

    def head(self, ref):
        data = self._get("commits/" + quote(ref, safe=""), "sha", 256)
        revision = data.decode("ascii").strip()
        _require(SHA.fullmatch(revision), "GitHub 커밋 SHA를 확인하세요.")
        return revision

    def read(self, revision, name, limit):
        return self._get(f"contents/{quote(name)}?ref={revision}", "raw+json", limit)


def _file_names(files):
    _require(isinstance(files, dict) and len(files) <= 64, "파일 목록을 확인하세요.")
    seen = set()
    for name, digest in files.items():
        _require(isinstance(digest, str) and HASH.fullmatch(digest), "파일 SHA-256을 확인하세요.")
        _require(len(name) <= 180 and name.casefold() not in seen and
                 (name == "angle.png" or name.endswith((".py", ".json"))), "허용되지 않는 파일 이름입니다.")
        seen.add(name.casefold())
        parts = name.split("/")
        _require(len(parts) <= 6 and all(
            re.fullmatch(r"[a-zA-Z0-9_가-힣-][a-zA-Z0-9_가-힣.-]{0,79}", p) and
            not p.endswith(".") and not DEVICE.fullmatch(p.split(".")[0]) for p in parts
        ), "파일 경로를 확인하세요.")
    _require(not any(n.startswith(other + "/") for n in seen for other in seen),
             "파일과 폴더 경로가 겹칩니다.")


def _text(value, length):
    return (isinstance(value, str) and len(value) <= length and bool(value.strip())
            and not re.search(r"[\x00-\x1f\x7f]", value))


def validate_design(item):
    if "design_id" in item and item.get("kind") == "part":
        value = item["design_id"]
        _require(isinstance(value, str) and re.fullmatch(r"[a-z0-9가-힣][a-z0-9가-힣-]{0,63}", value),
                 "부품 design_id는 1~64자의 소문자, 한글, 숫자, 하이픈으로 지정하세요.")


def _catalog(data, legacy=False):
    _require(isinstance(data, dict) and type(data.get("schema")) is int and data["schema"] == 1
             and isinstance(data.get("items"), list) and len(data["items"]) <= 5000,
             "지원하지 않는 catalog.json 형식입니다.")
    root = data.get("files", {})
    _file_names(root)
    _require(set(root) <= {"rebuild.py"}, "루트 실행 파일 이름을 확인하세요.")
    seen = set()
    for item in data["items"]:
        _require(isinstance(item, dict) and type(item.get("schema")) is int and item["schema"] == 1,
                 "항목 형식을 확인하세요.")
        key = item.get("id")
        kind = item.get("kind")
        _require(isinstance(key, str) and len(key.encode("utf-8")) <= 255 and ID.fullmatch(key) and key not in seen
                 and int(key.rsplit("-v", 1)[1]) > 0, "중복되거나 잘못된 항목 ID입니다.")
        seen.add(key)
        validate_design(item)
        _require(kind in ("model", "part") and item.get("path") == f"{kind}s/{key}",
                 "항목 종류와 상대 경로를 확인하세요.")
        for field in ("title", "category", "description"):
            _require(_text(item.get(field), 4096 if field == "description" else 256),
                     f"항목 {field} 값을 확인하세요.")
        for field in ("tags", "parts", "components"):
            values = item.get(field, [] if field == "components" else None)
            _require(isinstance(values, list) and len(values) <= 4096 and all(_text(v, 256) for v in values),
                     f"항목 {field} 목록을 확인하세요.")
        for field in ("parameters", "mount"):
            _require(isinstance(item.get(field, {}), dict), f"항목 {field} 값을 확인하세요.")
        for name, rule in item.get("parameters", {}).items():
            _require(name.isidentifier() and isinstance(rule, dict) and rule.get("type") in ("integer", "number"),
                     "매개변수 형식을 확인하세요.")
            bounds = [rule.get(k) for k in ("min", "default", "max")]
            types = (int,) if rule["type"] == "integer" else (int, float)
            _require(all(type(v) in types for v in bounds) and bounds == sorted(bounds),
                     "매개변수 기본값과 허용 범위를 확인하세요.")
        files = item.get("files")
        _file_names(files)
        required = {"angle.png", "base.py" if kind == "model" else "part.py"}
        if not legacy:
            required.add("manifest.json")
        _require(item.get("preview") == "angle.png" and required <= files.keys(), "필수 항목 파일이 빠졌습니다.")
    return data["items"], root


def _registry(home, alias):
    return _safe(home, f"sources/{_alias(alias)}.json")


def _encode(record):
    return json.dumps(record, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _publish(path, data, *, replace=False):
    """Install a complete file on the same filesystem. Cached objects are never overwritten."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".incoming-", delete=False) as tmp:
        candidate = Path(tmp.name)
        try:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            tmp.close()
            candidate.unlink(missing_ok=True)
            raise
    try:
        if replace:
            candidate.replace(path)
        else:
            try:
                if os.name == "nt":
                    candidate.rename(path)  # Windows rename refuses to replace existing files.
                else:
                    os.link(candidate, path)
            except FileExistsError:
                _require(not path.is_symlink() and _local(path, len(data)) == data, "이미 존재하는 캐시가 다릅니다.")
    finally:
        candidate.unlink(missing_ok=True)


def get_source(home, alias):
    """Read the last successfully published snapshot without contacting its repository."""
    path = _registry(home, alias)
    if not path.exists():
        raise FileNotFoundError(f"등록되지 않은 저장소입니다  {alias}")
    data = _json(_local(path, CATALOG_LIMIT * 2))
    _require(isinstance(data, dict) and data.get("alias") == alias, "저장소 별칭이 일치하지 않습니다.")
    expected = data.pop("checksum", None)
    _require(sha256(_encode(data)).hexdigest() == expected, "저장소 목록 캐시가 변경되었습니다.")
    repo = _repository(data.get("repo"))
    _ref(data.get("ref"))
    revision = data.get("revision")
    pattern = HASH if Path(repo).is_absolute() else SHA
    _require(isinstance(revision, str) and pattern.fullmatch(revision), "저장소 리비전을 확인하세요.")
    _catalog(data, (repo, revision) == LEGACY)
    data.pop("schema")
    return data


def list_sources(home):
    directory = _safe(home, "sources")
    return [get_source(home, path.stem) for path in sorted(directory.glob("*.json"))]


def unlink(home, alias):
    """Forget the source, retaining immutable snapshots already used by jobs."""
    _registry(home, alias).unlink()


def sync(home, alias, repo, ref="main", *, force=False):
    """Resolve one ref, then read only its catalog. A failed sync leaves the prior record intact."""
    repo = _repository(os.fspath(repo))
    _ref(ref)
    path = _registry(home, alias)
    previous = get_source(home, alias) if path.exists() else None
    if previous:
        _require(previous["repo"] == repo, "이미 사용 중인 별칭입니다. 다른 별칭을 지정하세요.")
    raw = None
    if Path(repo).is_absolute():
        raw = _local(_safe(repo, "catalog.json"), CATALOG_LIMIT)
        revision = sha256(raw).hexdigest()
    else:
        github = _GitHub(repo)
        revision = github.head(ref)
        if SHA.fullmatch(ref.lower()):
            _require(revision == ref.lower(), "요청한 GitHub 커밋 SHA와 응답이 다릅니다.")
    same = previous and previous["revision"] == revision
    if same and not force:
        if previous["ref"] == ref:
            return previous
        items, files = previous["items"], previous["files"]
    else:
        legacy = (repo, revision) == LEGACY
        if legacy:
            raw = _local(Path(__file__).with_name("legacy_catalog.json"), CATALOG_LIMIT)
        elif raw is None:
            raw = github.read(revision, "catalog.json", CATALOG_LIMIT)
        items, files = _catalog(_json(raw), legacy)
        if same:
            _require(items == previous["items"] and files == previous["files"],
                     "같은 리비전의 목록이 달라졌습니다.")
    record = dict(alias=alias, repo=repo, ref=ref, revision=revision, items=items, files=files)
    data = dict(record, schema=1)
    data["checksum"] = sha256(_encode(data)).hexdigest()
    payload = _encode(data)
    _require(len(payload) <= CATALOG_LIMIT * 2, "저장소 목록 크기 제한을 넘었습니다.")
    # Initial registration may race another sync while waiting for GitHub.
    _publish(path, payload, replace=previous is not None)
    return record


def _manifest(raw, item):
    # Each package independently declares its identity and its payload excluding the manifest itself.
    data = _json(raw)
    files = {k: v for k, v in item["files"].items() if k != "manifest.json"}
    _require(isinstance(data, dict) and data.get("id") == item["id"] and data.get("files") == files,
             "manifest.json과 목록의 파일 정보가 다릅니다.")
    if item["kind"] == "part":
        _require(("design_id" in item) == ("design_id" in data), "manifest.json과 목록의 design_id가 다릅니다.")
    for key in item.keys() - {"path", "files"}:
        # Python compares True equal to 1, which would hide a changed schema or parameter type.
        _require(key in data and _encode(data[key]) == _encode(item[key]),
                 f"manifest.json과 목록의 {key} 정보가 다릅니다.")


def fetch(home, alias, item_id, *, preview_only=False, revision=None):
    """Return a verified item directory. A cache hit requires no GitHub or filesystem source access."""
    source = get_source(home, alias)
    rev = source["revision"]
    _require(revision is None or revision == rev, "선택한 리비전이 바뀌었습니다. 항목을 다시 확인하세요.")
    item = next((x for x in source["items"] if x["id"] == item_id), None)
    _require(item is not None, "저장소에서 항목을 찾지 못했습니다.")
    repo = source["repo"]
    github = None if Path(repo).is_absolute() else _GitHub(repo)
    base = f"sources/cache/{alias}/{rev}"
    prefix = item["path"] + "/"
    target = _safe(home, base + "/" + item["path"])
    wanted = dict(source["files"]) if item["kind"] == "model" and not preview_only else {}
    for name, digest in item["files"].items():
        if not preview_only or name == item["preview"]:
            wanted[prefix + name] = digest

    pending = {}
    remaining = PACKAGE_LIMIT
    for name, expected in wanted.items():
        path = _safe(home, f"{base}/{name}")
        limit = min(remaining, (12 if name.endswith(".png") else 4) * MIB)
        if path.exists():
            raw = _local(path, limit)
        else:
            raw = github.read(rev, name, limit) if github else _local(_safe(repo, name), limit)
            pending[name] = raw
        _require(sha256(raw).hexdigest() == expected, f"SHA-256 불일치  {name}")
        remaining -= len(raw)
        if name == prefix + "manifest.json":
            _manifest(raw, item)
        if name == prefix + item["preview"]:
            _require(raw.startswith(b"\x89PNG\r\n\x1a\n"), "PNG 미리보기를 확인하세요.")
    # No writes until every requested file and the manifest have passed verification.
    for name, raw in pending.items():
        _publish(_safe(home, f"{base}/{name}"), raw)
    return target
