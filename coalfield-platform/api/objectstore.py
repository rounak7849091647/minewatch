"""
Where a document's bytes actually live.

WHAT WAS MISSING. `documents.document` has carried an `object_key` column since
the first schema, and nothing has ever read or written it. The platform holds
document METADATA -- title, category, page count, extracted fields, the text of
each page -- and not one byte of any actual PDF. An officer can search a mine
plan and cannot open it.

WHY THIS DOES NOT PICK MinIO. The object store is an OPEN decision
(DECISIONS.md: "MinIO (AGPL) or an Apache-2.0 alternative", owner architecture
+ compliance, needed by SRS). Writing `import minio` here would settle by
default a licensing question somebody is being paid to answer. So this is an
interface with two backends -- a local filesystem one that needs nothing, and
an S3-compatible one that works against MinIO, Ceph, Garage, R2 or S3 alike --
and the choice stays a config value.

    MINEWATCH_OBJECT_STORE=file:///var/lib/minewatch/objects
    MINEWATCH_OBJECT_STORE=s3://bucket?endpoint=https://...&region=...

THE KEY IS NOT THE PATH. `object_key` is an opaque identifier, and a caller
must never build a filesystem path out of one. A key arriving from the
database, a URL or a form is untrusted input, and "documents/../../etc/passwd"
resolves to something real if you join it naively. `_resolve()` is the only
place a key becomes a path, and it refuses anything that escapes the root.

WHAT IT DELIBERATELY DOES NOT DO. No deletion. A document referenced by an
enforcement case is evidence, and this module has no business being the thing
that can make it vanish; retention and disposal are a policy with a retention
schedule behind them, not a convenience method. Nothing here writes to the
database either -- the caller records the key it was given, so a failed upload
cannot leave a row pointing at bytes that do not exist.
"""

import hashlib
import os
import pathlib
import re
import shutil
import tempfile
from urllib.parse import urlparse, parse_qs

# A key is a /-separated set of segments. No absolute paths, no traversal, no
# backslashes, no control characters, no leading or trailing separators.
_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

MAX_KEY_LEN = 512


class ObjectStoreError(Exception):
    pass


class KeyError_(ObjectStoreError):
    """A key that is not usable. Separate so a caller can tell it from I/O."""


def validate_key(key):
    """
    The one gate. Returns the key unchanged, or raises.

    Rejecting rather than sanitising is deliberate: a key that had to be
    cleaned up is a key that came from somewhere unexpected, and quietly
    rewriting it turns a bug into a file in the wrong place.
    """
    if not isinstance(key, str) or not key:
        raise KeyError_("object key must be a non-empty string")
    if len(key) > MAX_KEY_LEN:
        raise KeyError_(f"object key longer than {MAX_KEY_LEN} characters")
    if "\\" in key or "\x00" in key:
        raise KeyError_("object key may not contain backslashes or nulls")
    segments = key.split("/")
    if any(s in ("", ".", "..") for s in segments):
        raise KeyError_(
            f"object key {key!r} has an empty or relative segment; keys are "
            "opaque identifiers, not paths")
    for s in segments:
        if not _SEGMENT.match(s):
            raise KeyError_(
                f"segment {s!r} in object key {key!r} is not allowed: use "
                "letters, digits, dot, underscore and hyphen, starting with a "
                "letter or digit")
    return key


def key_for(*, mine_code, document_id, version, filename):
    """
    A key that reads as something when a human sees it in a bucket listing,
    without ever being parsed back. Slashes are namespacing, not directories.
    """
    safe_mine = re.sub(r"[^A-Za-z0-9]+", "-", str(mine_code)).strip("-")
    ext = pathlib.Path(str(filename)).suffix.lower()
    ext = ext if re.fullmatch(r"\.[a-z0-9]{1,8}", ext or "") else ""
    return validate_key(
        f"documents/{safe_mine or 'unknown'}/{int(document_id)}"
        f"/v{int(version)}{ext}")


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class FileStore:
    """
    The filesystem backend. Suitable for a single node and for CI; it is not
    replicated and it is not the production answer, which is why the URL that
    selects it is a config value.
    """

    scheme = "file"

    def __init__(self, root):
        self.root = pathlib.Path(root).resolve()

    def _resolve(self, key):
        validate_key(key)
        # resolve() AFTER joining, then confirm containment. Checking the key
        # text alone is not enough: a symlink inside the root can still point
        # out of it, and only resolution catches that.
        target = (self.root / key).resolve()
        if target != self.root and self.root not in target.parents:
            raise KeyError_(f"object key {key!r} resolves outside the store")
        return target

    def put(self, key, source_path):
        """
        Write, atomically, and return what was stored.

        Temp-file-then-rename because a reader must never see a half-written
        object: a truncated PDF attached to a show-cause notice is worse than
        a missing one, because it looks like it worked.
        """
        target = self._resolve(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(target.parent), suffix=".part")
        os.close(fd)
        try:
            shutil.copyfile(source_path, tmp)
            os.replace(tmp, target)
        except BaseException:
            pathlib.Path(tmp).unlink(missing_ok=True)
            raise
        return {"key": key, "bytes": target.stat().st_size,
                "sha256": sha256_of(target), "backend": "file"}

    def get(self, key, dest_path):
        src = self._resolve(key)
        if not src.is_file():
            raise ObjectStoreError(f"no object at {key!r}")
        shutil.copyfile(src, dest_path)
        return {"key": key, "bytes": src.stat().st_size}

    def open(self, key):
        src = self._resolve(key)
        if not src.is_file():
            raise ObjectStoreError(f"no object at {key!r}")
        return src.open("rb")

    def exists(self, key):
        try:
            return self._resolve(key).is_file()
        except KeyError_:
            return False

    def stat(self, key):
        src = self._resolve(key)
        if not src.is_file():
            raise ObjectStoreError(f"no object at {key!r}")
        st = src.stat()
        return {"key": key, "bytes": st.st_size, "backend": "file"}


class S3Store:
    """
    Anything that speaks the S3 API: MinIO, Ceph RGW, Garage, R2, S3 itself.

    boto3 is imported inside the methods, not at module scope, so a deployment
    using the filesystem backend does not carry an AWS SDK it never calls --
    and so `import objectstore` keeps working on a machine that has not
    installed one.
    """

    scheme = "s3"

    def __init__(self, bucket, endpoint=None, region=None):
        self.bucket = bucket
        self.endpoint = endpoint
        self.region = region

    def _client(self):
        try:
            import boto3
        except ImportError as e:                               # pragma: no cover
            raise ObjectStoreError(
                "the s3 backend needs boto3:  pip install boto3") from e
        return boto3.client("s3", endpoint_url=self.endpoint,
                            region_name=self.region)

    def put(self, key, source_path):
        validate_key(key)
        self._client().upload_file(str(source_path), self.bucket, key)
        return {"key": key, "bytes": os.path.getsize(source_path),
                "sha256": sha256_of(source_path), "backend": "s3"}

    def get(self, key, dest_path):
        validate_key(key)
        self._client().download_file(self.bucket, key, str(dest_path))
        return {"key": key, "bytes": os.path.getsize(dest_path)}

    def open(self, key):
        validate_key(key)
        obj = self._client().get_object(Bucket=self.bucket, Key=key)
        return obj["Body"]

    def exists(self, key):
        try:
            validate_key(key)
            self._client().head_object(Bucket=self.bucket, Key=key)
            return True
        except Exception:                                      # noqa: BLE001
            return False

    def stat(self, key):
        validate_key(key)
        h = self._client().head_object(Bucket=self.bucket, Key=key)
        return {"key": key, "bytes": h["ContentLength"], "backend": "s3"}


def from_url(url):
    """
    Build a store from the configured URL, or say precisely what was wrong.

    An unset or malformed store is a startup error rather than a lazily
    discovered one: a platform that accepts an upload and then cannot say
    where it went is worse than one that refuses to start.
    """
    if not url:
        raise ObjectStoreError(
            "no object store configured; set MINEWATCH_OBJECT_STORE to "
            "file:///path or s3://bucket?endpoint=...")
    u = urlparse(url)
    if u.scheme == "file":
        path = u.path or u.netloc
        if not path:
            raise ObjectStoreError(f"file store URL has no path: {url!r}")
        return FileStore(path)
    if u.scheme == "s3":
        if not u.netloc:
            raise ObjectStoreError(f"s3 store URL has no bucket: {url!r}")
        q = parse_qs(u.query)
        return S3Store(u.netloc,
                       endpoint=(q.get("endpoint") or [None])[0],
                       region=(q.get("region") or [None])[0])
    raise ObjectStoreError(
        f"unsupported object store scheme {u.scheme!r}; use file: or s3:")


def from_env(env=None):
    env = os.environ if env is None else env
    return from_url(env.get("MINEWATCH_OBJECT_STORE"))
