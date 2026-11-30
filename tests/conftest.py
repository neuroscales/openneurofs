"""Fake OpenNeuro instance: GraphQL (recorded-style answers) + files."""
import asyncio
import re
import socket
import threading

import fsspec
import pytest
from aiohttp import web

SHA = "c" * 64
FILES = {
    "README": b"Hello OpenNeuro\n",
    "dataset_description.json": b'{"Name": "x"}',
    "sub-01/anat/sub-01_T1w.nii.gz": bytes(range(100)),
    "sub-01/anat/sub-01_T1w.json": b"{}",
}
# tree id -> directory path
TREES = {None: "", "tree-sub01": "sub-01", "tree-anat": "sub-01/anat"}


def _record(path, base, annexed_url=True):
    """A `files` record as returned by the API."""
    name = path.rsplit("/", 1)[-1]
    if path in FILES:
        data = FILES[path]
        annexed = path.endswith(".nii.gz")
        key = f"SHA256E-s{len(data)}--{SHA}.nii.gz" if annexed else None
        return {
            "id": key or f"git-{name}", "filename": name,
            "directory": False, "size": len(data), "annexed": annexed,
            "urls": [f"{base}/s3/{path}"] if annexed_url and annexed else [],
        }
    tree = next(t for t, p in TREES.items() if p == path)
    return {"id": tree, "filename": name, "directory": True,
            "size": 0, "annexed": False, "urls": []}


def _children(parent):
    paths = set(FILES)
    for p in FILES:
        parts = p.split("/")
        paths |= {"/".join(parts[:i]) for i in range(1, len(parts))}
    pre = parent + "/" if parent else ""
    return sorted(p for p in paths
                  if p.startswith(pre) and "/" not in p[len(pre):])


def _descendants(parent):
    out = []
    for p in _children(parent):
        out.append(p)
        if p not in FILES:
            out += _descendants(p)
    return out


@pytest.fixture
def server():
    state = {"queries": [], "auth": [], "ranges": []}

    async def graphql(request):
        query = (await request.json())["query"]
        state["queries"].append(query)
        state["auth"].append(request.headers.get("Authorization"))
        base = f"{request.scheme}://{request.host}"
        if "latestSnapshot" in query:
            return web.json_response(
                {"data": {"dataset": {"latestSnapshot": {"tag": "1.0.2"}}}})
        if "draft" in query and not request.headers.get("Authorization"):
            return web.json_response({"data": {"dataset": None},
                                      "errors": [{"message": "forbidden"}]})
        m = re.search(r'tree: "([^"]+)"', query)
        parent = TREES[m[1] if m else None]
        if "recursive: true" in query:
            # Files only, with filenames relative to the listed tree.
            pre = parent + "/" if parent else ""
            paths = [p for p in _descendants(parent) if p in FILES]
            recs = [dict(_record(p, base), filename=p[len(pre):])
                    for p in paths]
        else:
            recs = [_record(p, base) for p in _children(parent)]
        node = {"files": recs}
        if "draft" in query:
            data = {"dataset": {"draft": node}}
        else:
            data = {"snapshot": node}
        return web.json_response({"data": data})

    def serve_file(path, request):
        data = FILES[path]
        rng = request.headers.get("Range")
        state["ranges"].append(rng)
        if rng:
            a, b = rng[len("bytes="):].split("-")
            data = data[int(a):int(b) + 1 if b else None]
            return web.Response(body=data, status=206)
        return web.Response(body=data)

    async def s3(request):
        return serve_file(request.match_info["path"], request)

    async def crn(request):
        state["auth"].append(request.headers.get("Authorization"))
        return serve_file(request.match_info["path"].replace(":", "/"),
                          request)

    app = web.Application()
    app.router.add_post("/crn/graphql", graphql)
    app.router.add_get("/s3/{path:.+}", s3)
    app.router.add_get("/crn/datasets/{ds}/snapshots/{tag}/files/{path}", crn)
    app.router.add_get("/crn/datasets/{ds}/files/{path}", crn)

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    loop = asyncio.new_event_loop()
    runner = web.AppRunner(app)
    started = threading.Event()

    def run():
        asyncio.set_event_loop(loop)
        loop.run_until_complete(runner.setup())
        loop.run_until_complete(web.SockSite(runner, sock).start())
        started.set()
        loop.run_forever()

    threading.Thread(target=run, daemon=True).start()
    started.wait(10)
    state["url"] = f"http://127.0.0.1:{port}/crn/graphql"
    yield state
    asyncio.run_coroutine_threadsafe(runner.cleanup(), loop).result(10)
    loop.call_soon_threadsafe(loop.stop)


@pytest.fixture
def fs(server, monkeypatch):
    monkeypatch.delenv("OPENNEURO_API_KEY", raising=False)
    monkeypatch.setattr("openneurofs._auth.resolve_token",
                        lambda token=None: token)
    monkeypatch.setattr("openneurofs._fs.resolve_token",
                        lambda token=None: token)
    fsspec.AbstractFileSystem.clear_instance_cache()
    from openneurofs import OpenNeuroFileSystem
    return OpenNeuroFileSystem(url=server["url"], skip_instance_cache=True)


