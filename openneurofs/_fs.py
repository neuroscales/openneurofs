"""`OpenNeuroFileSystem`: read-only fsspec filesystem over the GraphQL API."""
from __future__ import annotations

import posixpath
import weakref
from urllib.parse import quote

import aiohttp
from fsspec.asyn import AsyncFileSystem, sync, sync_wrapper
from fsspec.spec import AbstractBufferedFile

from . import _graphql as gql
from ._auth import resolve_token

DEFAULT_URL = "https://openneuro.org/crn/graphql"
PROTOCOL = "openneuro"


async def get_client(**kwargs):
    """Default session factory: ``aiohttp.ClientSession(**kwargs)``."""
    return aiohttp.ClientSession(**kwargs)


def _readonly(*args, **kwargs):
    raise PermissionError("openneurofs is read-only")


class OpenNeuroFileSystem(AsyncFileSystem):
    """Read-only access to OpenNeuro datasets.

    Paths are ``<dataset>[@<tag>|@draft]/<path>``; the ``dataset@tag``
    part plays the role of a bucket.

    Parameters
    ----------
    tag : str, optional
        Snapshot tag used for paths without one. It is an error if a path
        carries another tag. Without it, the latest tag of each dataset is
        resolved once and cached.
    url : str
        GraphQL endpoint of the instance.
    token : str, optional
        API key. Defaults to ``$OPENNEURO_API_KEY``, then the keyring.
    client_kwargs : dict, optional
        Passed to ``aiohttp.ClientSession`` (e.g. ``timeout``,
        ``connector``, ``headers``). ``trust_env`` defaults to True.
        Skip TLS verification with
        ``{"connector": aiohttp.TCPConnector(ssl=False)}``.
    get_client : callable, optional
        Coroutine function ``get_client(**client_kwargs)`` returning an
        ``aiohttp.ClientSession``, as in fsspec's ``HTTPFileSystem``.

    The session is opened lazily. Close it with ``close()``,
    ``await fs._close()`` or ``async with fs:``; the next call opens a
    new one. It is also closed when the filesystem is garbage-collected.
    """

    protocol = PROTOCOL
    root_marker = ""

    def __init__(self, tag=None, url=DEFAULT_URL, token=None,
                 client_kwargs=None, get_client=get_client,
                 asynchronous=False, loop=None, **kwargs):
        super().__init__(asynchronous=asynchronous, loop=loop, **kwargs)
        self.tag = tag
        self.url = url
        self._token = token
        self._token_resolved = False
        self.client_kwargs = {"trust_env": True, **(client_kwargs or {})}
        self.get_client = get_client
        self._session = None
        self._finalizer = None
        self._latest = {}    # dataset -> tag
        # Listing cache: (dataset, tag, dir) -> [info]. Filled by `ls` and
        # `find`, read by `info`, `ls` and `find`. Snapshots are immutable;
        # ``@draft`` may change: use `invalidate_cache()` or a fresh
        # filesystem (``skip_instance_cache=True``) to refresh it.
        self._listings = {}
        self._recursive = set()  # (dataset, tag, dir) fully cached by find

    # ------------------------------------------------------------------
    #   URLs and paths
    # ------------------------------------------------------------------
    @classmethod
    def _strip_protocol(cls, path):
        if isinstance(path, list):
            return [cls._strip_protocol(p) for p in path]
        path = str(path)
        if path.startswith(PROTOCOL + "://"):
            path = path[len(PROTOCOL) + 3:]
        return path.strip("/")

    @classmethod
    def unstrip_protocol(cls, name):
        return f"{PROTOCOL}://{cls._strip_protocol(name)}"

    @staticmethod
    def _get_kwargs_from_urls(path):
        # The tag stays in the path; nothing to pass to the constructor.
        return {}

    def _split(self, path):
        """`ds@tag/a/b` -> (ds, tag or None, "a/b")."""
        path = self._strip_protocol(path)
        bucket, _, rel = path.partition("/")
        dataset, _, tag = bucket.partition("@")
        if not dataset:
            raise ValueError("Path must start with a dataset id")
        tag = tag or None
        if tag and self.tag and tag != self.tag:
            raise ValueError(
                f"Tag {tag!r} in path disagrees with tag={self.tag!r}")
        return dataset, tag or self.tag, rel.strip("/")

    async def _resolve(self, path):
        dataset, tag, rel = self._split(path)
        if tag is None:
            if dataset not in self._latest:
                session = await self.set_session()
                self._latest[dataset] = await gql.latest_tag(
                    session, self.url, self.token, dataset)
            tag = self._latest[dataset]
        return dataset, tag, rel

    @staticmethod
    def _join(dataset, tag, rel):
        return f"{dataset}@{tag}" + (f"/{rel}" if rel else "")

    # ------------------------------------------------------------------
    #   Session and token
    # ------------------------------------------------------------------
    @property
    def token(self):
        if not self._token_resolved:
            self._token = resolve_token(self._token)
            self._token_resolved = True
        return self._token

    async def set_session(self):
        """Return the aiohttp session, opening it if needed."""
        if self._session is None or self._session.closed:
            self._session = await self.get_client(**self.client_kwargs)
            if not self.asynchronous:
                self._finalizer = weakref.finalize(
                    self, self.close_session, self.loop, self._session)
        return self._session

    @staticmethod
    def close_session(loop, session):
        """Close ``session`` from a finalizer (as ``HTTPFileSystem``)."""
        if session.closed:
            return
        if loop is not None and loop.is_running():
            try:
                sync(loop, session.close, timeout=0.1)
                return
            except Exception:
                pass
        connector = getattr(session, "_connector", None)
        if connector is not None:
            # close after the loop is dead
            connector._close()

    async def _close(self):
        """Close the session (idempotent); the next call reopens one."""
        session, self._session = self._session, None
        if self._finalizer is not None:
            self._finalizer.detach()
            self._finalizer = None
        if session is not None and not session.closed:
            await session.close()

    close = sync_wrapper(_close)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self._close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ------------------------------------------------------------------
    #   Listing
    # ------------------------------------------------------------------
    def _to_info(self, dataset, tag, parent, f):
        name = f["filename"]
        if parent:
            name = f"{parent}/{name}"
        directory = bool(f.get("directory"))
        info = {
            "name": self._join(dataset, tag, name),
            "size": 0 if directory else f.get("size"),
            "type": "directory" if directory else "file",
            "id": f.get("id"),
            "urls": f.get("urls") or [],
            "annexed": bool(f.get("annexed")),
        }
        if f.get("annexed"):
            # The annex key (e.g. ``MD5E-s<size>--<md5>.ext``) is the `id`.
            info.update(gql.digests_from_annex_key(f.get("id")))
        return info

    def invalidate_cache(self, path=None):
        """Forget cached listings of `path` and below (all if None)."""
        if path is None:
            self._listings.clear()
            self._recursive.clear()
            self._latest.clear()
        else:
            dataset, tag, rel = self._split(path)
            tag = tag or self._latest.get(dataset)
            for cache in (self._listings, self._recursive):
                for key in [k for k in cache if k[0] == dataset
                            and (tag is None or k[1] == tag)
                            and (not rel or k[2] == rel
                                 or k[2].startswith(rel + "/"))]:
                    if isinstance(cache, dict):
                        del cache[key]
                    else:
                        cache.discard(key)
            # Subtrees containing `path` are no longer fully cached.
            self._recursive -= {k for k in self._recursive
                                if k[0] == dataset and self._covers(k[2], rel)}
        super().invalidate_cache(path)

    @staticmethod
    def _covers(top, rel):
        return not top or rel == top or rel.startswith(top + "/")

    def _covered(self, dataset, tag, rel):
        """Is directory `rel` inside a subtree fully cached by `find`?"""
        while True:
            if (dataset, tag, rel) in self._recursive:
                return True
            if not rel:
                return False
            rel = posixpath.dirname(rel)

    async def _tree_id(self, dataset, tag, rel):
        info = await self._entry(dataset, tag, rel)
        if info["type"] != "directory":
            raise NotADirectoryError(self._join(dataset, tag, rel))
        if info.get("id") is None:  # implied by `find`: list the parent
            parent = posixpath.dirname(rel)
            tree = await self._tree_id(dataset, tag, parent) if parent \
                else None
            session = await self.set_session()
            raw = await gql.files(session, self.url, self.token,
                                  dataset, tag, tree=tree)
            entries = [self._to_info(dataset, tag, parent, f) for f in raw]
            self._listings[(dataset, tag, parent)] = entries
            info = next(i for i in entries if i["name"] == info["name"])
        return info["id"]

    def _fill(self, dataset, tag, rel, infos):
        """Cache a recursive listing of `rel` (file infos) by directory."""
        top = self._join(dataset, tag, rel)
        prefix = len(self._join(dataset, tag, ""))
        children = {rel: {}}
        for info in infos:
            name = info["name"]
            while True:
                d = posixpath.dirname(name)
                drel = d[prefix:].lstrip("/") if len(d) >= len(top) else None
                if drel is None:
                    break
                known = drel in children
                children.setdefault(drel, {})[name] = info
                if drel == rel or known:
                    break
                old = {i["name"]: i for i in self._listings.get(
                    (dataset, tag, posixpath.dirname(drel)), [])}
                info = old.get(d) or {
                    "name": d, "size": 0, "type": "directory", "id": None,
                    "urls": [], "annexed": False}
                name = d
        for drel, kids in children.items():
            self._listings[(dataset, tag, drel)] = [
                kids[k] for k in sorted(kids)]
        self._recursive.add((dataset, tag, rel))

    async def _entries(self, dataset, tag, rel):
        """Infos of the children of directory `rel` (cached)."""
        cache = (dataset, tag, rel)
        if cache not in self._listings:
            tree = await self._tree_id(dataset, tag, rel) if rel else None
            session = await self.set_session()
            raw = await gql.files(session, self.url, self.token,
                                  dataset, tag, tree=tree)
            self._listings[cache] = [
                self._to_info(dataset, tag, rel, f) for f in raw]
        return self._listings[cache]

    async def _entry(self, dataset, tag, rel):
        parent = posixpath.dirname(rel)
        name = self._join(dataset, tag, rel)
        for info in await self._entries(dataset, tag, parent):
            if info["name"] == name:
                return info
        raise FileNotFoundError(name)

    async def _info(self, path, **kwargs):
        dataset, tag, rel = await self._resolve(path)
        if not rel:
            return {"name": self._join(dataset, tag, ""), "size": 0,
                    "type": "directory"}
        return dict(await self._entry(dataset, tag, rel))

    async def _ls(self, path, detail=True, **kwargs):
        dataset, tag, rel = await self._resolve(path)
        try:
            out = await self._entries(dataset, tag, rel)
        except NotADirectoryError:
            out = [await self._entry(dataset, tag, rel)]
        out = [dict(i) for i in out]
        return out if detail else [i["name"] for i in out]

    async def _find(self, path, maxdepth=None, withdirs=False, detail=False,
                    **kwargs):
        if maxdepth is not None:
            return await super()._find(path, maxdepth=maxdepth,
                                       withdirs=withdirs, detail=detail,
                                       **kwargs)
        dataset, tag, rel = await self._resolve(path)
        tree = None
        if rel:
            info = await self._info(path)
            if info["type"] != "directory":
                return {info["name"]: info} if detail else [info["name"]]
        if self._covered(dataset, tag, rel):
            infos, todo = [], [rel]
            while todo:
                for i in self._listings[(dataset, tag, todo.pop())]:
                    if i["type"] == "directory":
                        todo.append(i["name"].split("/", 1)[1])
                    else:
                        infos.append(dict(i))
        else:
            if rel:
                tree = await self._tree_id(dataset, tag, rel)
            session = await self.set_session()
            raw = await gql.files(session, self.url, self.token, dataset,
                                  tag, tree=tree, recursive=True)
            infos = [self._to_info(dataset, tag, rel, f) for f in raw]
            self._fill(dataset, tag, rel,
                       [i for i in infos if i["type"] == "file"])
            infos = [dict(i) for i in infos]
        if withdirs:
            # Recursive listings hold files only: add the implied directories.
            have = {i["name"] for i in infos}
            top = self._join(dataset, tag, rel)
            for i in list(infos):
                d = posixpath.dirname(i["name"])
                while d != top and len(d) > len(top) and d not in have:
                    have.add(d)
                    infos.append({"name": d, "size": 0, "type": "directory"})
                    d = posixpath.dirname(d)
            if rel:
                infos.append(await self._info(path))
        infos = sorted(
            (i for i in infos if withdirs or i["type"] == "file"),
            key=lambda i: i["name"])
        if detail:
            return {i["name"]: i for i in infos}
        return [i["name"] for i in infos]

    # ------------------------------------------------------------------
    #   Reading
    # ------------------------------------------------------------------
    def _file_url(self, dataset, tag, rel, info):
        if info["urls"]:
            return info["urls"][0], False
        crn = self.url.rsplit("/graphql", 1)[0]
        snap = "" if tag == "draft" else f"snapshots/{tag}/"
        path = quote(rel.replace("/", ":"))
        return f"{crn}/datasets/{dataset}/{snap}files/{path}", True

    async def _cat_file(self, path, start=None, end=None, **kwargs):
        dataset, tag, rel = await self._resolve(path)
        info = await self._entry(dataset, tag, rel)
        if info["type"] == "directory":
            raise IsADirectoryError(info["name"])
        url, same_host = self._file_url(dataset, tag, rel, info)
        size = info.get("size")
        if (start is not None and start < 0) or (end is not None and end < 0):
            start = max(0, size + start) if start and start < 0 else start
            end = size + end if end is not None and end < 0 else end
        headers = {}
        if same_host and self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if start or end is not None:
            if end is not None and end <= (start or 0):
                return b""
            last = "" if end is None else str(end - 1)
            headers["Range"] = f"bytes={start or 0}-{last}"
        session = await self.set_session()
        async with session.get(url, headers=headers) as r:
            if r.status == 404:
                raise FileNotFoundError(info["name"])
            r.raise_for_status()
            data = await r.read()
        if r.status == 200 and "Range" in headers:  # range ignored
            data = data[start or 0:end]
        return data

    def _open(self, path, mode="rb", block_size=None, **kwargs):
        if mode != "rb":
            _readonly()
        return OpenNeuroFile(self, path, mode=mode,
                             block_size=block_size or "default", **kwargs)

    # ------------------------------------------------------------------
    #   Read-only
    # ------------------------------------------------------------------
    _pipe_file = _put_file = _rm_file = _rm = _cp_file = _readonly
    _mkdir = _makedirs = _readonly
    mkdir = makedirs = rmdir = touch = mv = _readonly
    pipe_file = put_file = rm_file = rm = cp_file = _readonly


class OpenNeuroFile(AbstractBufferedFile):
    """Read-only buffered file fetching byte ranges via `cat_file`."""

    def __init__(self, fs, path, **kwargs):
        if "size" not in kwargs:
            kwargs["size"] = fs.info(path)["size"]
        super().__init__(fs, path, **kwargs)

    def _fetch_range(self, start, end):
        return self.fs.cat_file(self.path, start=start, end=end)
