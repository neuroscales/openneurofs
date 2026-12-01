import fsspec
import pytest
from conftest import FILES, SHA

from openneurofs import OpenNeuroFileSystem
from openneurofs._graphql import digests_from_annex_key

DS = "ds000001@1.0.0"


def test_paths():
    fs = OpenNeuroFileSystem
    assert fs._strip_protocol(f"openneuro://{DS}/README/") == f"{DS}/README"
    assert fs.unstrip_protocol(f"{DS}/README") == f"openneuro://{DS}/README"
    assert fs._get_kwargs_from_urls(f"openneuro://{DS}/README") == {}


def test_ls_root(fs):
    assert fs.ls(f"openneuro://{DS}", detail=False) == [
        f"{DS}/README", f"{DS}/dataset_description.json", f"{DS}/sub-01"]


def test_ls_nested(fs, server):
    assert fs.ls(f"{DS}/sub-01", detail=False) == [f"{DS}/sub-01/anat"]
    out = fs.ls(f"{DS}/sub-01/anat")
    assert [i["name"] for i in out] == [
        f"{DS}/sub-01/anat/sub-01_T1w.json",
        f"{DS}/sub-01/anat/sub-01_T1w.nii.gz"]
    assert 'tree: "tree-anat"' in server["queries"][-1]
    assert len(server["queries"]) == 3  # root, sub-01, anat (cached)


def test_find_glob_walk(fs, server):
    expected = sorted(f"{DS}/{p}" for p in FILES)
    assert fs.find(DS) == expected
    assert "recursive: true" in server["queries"][-1]
    assert fs.find(f"{DS}/sub-01") == expected[2:]
    assert fs.glob(f"{DS}/sub-01/*/*.json") == [
        f"{DS}/sub-01/anat/sub-01_T1w.json"]
    walked = [root for root, _, _ in fs.walk(DS)]
    assert walked == [DS, f"{DS}/sub-01", f"{DS}/sub-01/anat"]


def test_info(fs):
    info = fs.info(f"{DS}/sub-01/anat/sub-01_T1w.nii.gz")
    assert info["type"] == "file" and info["size"] == 100
    assert info["annexed"] and info["sha256"] == SHA
    assert info["urls"][0].endswith("/s3/sub-01/anat/sub-01_T1w.nii.gz")
    assert fs.info(f"{DS}/sub-01")["type"] == "directory"
    assert fs.isdir(DS)
    with pytest.raises(FileNotFoundError):
        fs.info(f"{DS}/nope")


def test_cat_file(fs, server):
    path = f"{DS}/sub-01/anat/sub-01_T1w.nii.gz"
    assert fs.cat_file(path, start=10, end=20) == bytes(range(10, 20))
    assert server["ranges"][-1] == "bytes=10-19"
    assert fs.cat_file(path, start=-5) == bytes(range(95, 100))
    assert fs.cat_file(f"{DS}/README") == FILES["README"]  # fallback URL


def test_open(fs):
    with fs.open(f"{DS}/sub-01/anat/sub-01_T1w.nii.gz") as f:
        f.seek(50)
        assert f.read(3) == bytes([50, 51, 52])


def test_latest(fs, server):
    assert fs.ls("ds000001", detail=False)[0] == "ds000001@1.0.2/README"
    fs.ls("ds000001/sub-01")
    assert sum("latestSnapshot" in q for q in server["queries"]) == 1
    assert 'tag: "1.0.2"' in server["queries"][-1]


def test_tag_option(server):
    fs = OpenNeuroFileSystem(url=server["url"], tag="1.0.0",
                             skip_instance_cache=True)
    assert fs.ls("ds000001", detail=False)[0] == f"{DS}/README"
    with pytest.raises(ValueError, match="disagrees"):
        fs.ls("ds000001@2.0.0")


def test_draft_token(server):
    fs = OpenNeuroFileSystem(url=server["url"], token="secret",
                             skip_instance_cache=True)
    assert fs.cat_file("ds000001@draft/README") == FILES["README"]
    assert "draft" in server["queries"][-1]
    assert server["auth"][-1] == "Bearer secret"


def test_token_env(monkeypatch):
    from openneurofs._auth import resolve_token
    monkeypatch.setenv("OPENNEURO_API_KEY", "env")
    assert resolve_token("arg") == "arg"
    assert resolve_token() == "env"


def test_readonly(fs):
    with pytest.raises(PermissionError):
        fs.pipe_file(f"{DS}/x", b"x")
    with pytest.raises(PermissionError):
        fs.open(f"{DS}/x", "wb")
    with pytest.raises(PermissionError):
        fs.rm(f"{DS}/README")


def test_fsspec_open(server):
    fsspec.AbstractFileSystem.clear_instance_cache()
    with fsspec.open(f"openneuro://{DS}/README", url=server["url"],
                     token="") as f:
        assert f.read() == FILES["README"]
    assert type(fsspec.filesystem("openneuro")) is OpenNeuroFileSystem


def test_digests():
    assert digests_from_annex_key("MD5E-s5--" + "D" * 32 + ".json") == {
        "md5": "d" * 32}
    assert digests_from_annex_key("not-a-key") == {}


def _strip(info):
    # Directories implied by `find` carry no tree `id`.
    return {k: v for k, v in info.items()
            if not (k == "id" and info["type"] == "directory")}


def test_find_fills_cache(fs, server):
    found = fs.find(DS, detail=True)
    n = len(server["queries"])
    paths = list(found) + [f"{DS}/sub-01", f"{DS}/sub-01/anat"]
    infos = {p: fs.info(p) for p in paths}
    lists = {d: fs.ls(d) for d in (DS, f"{DS}/sub-01", f"{DS}/sub-01/anat")}
    assert fs.find(f"{DS}/sub-01", detail=True)
    assert len(server["queries"]) == n  # 0 requests
    for p, i in found.items():
        assert infos[p] == i
    fresh = OpenNeuroFileSystem(url=server["url"], skip_instance_cache=True)
    for p, i in infos.items():
        assert _strip(i) == _strip(fresh.info(p))
    for d, out in lists.items():
        assert [_strip(i) for i in out] == [_strip(i) for i in fresh.ls(d)]
    assert fs.find(DS) == fresh.find(DS)
    # Implied directory ids are resolved on demand.
    assert fs.ls(f"{DS}/sub-01/anat") == fresh.ls(f"{DS}/sub-01/anat")
    fs.invalidate_cache()
    n = len(server["queries"])
    fs.info(f"{DS}/README")
    assert len(server["queries"]) == n + 1


def test_ls_fills_cache(fs, server):
    out = fs.ls(f"{DS}/sub-01/anat")
    n = len(server["queries"])
    assert [fs.info(i["name"]) for i in out] == out
    assert len(server["queries"]) == n
    fs.invalidate_cache(f"{DS}/sub-01/anat")
    fs.info(out[0]["name"])
    assert len(server["queries"]) == n + 1


def test_find_subdir_after_find_root(fs, server):
    fs.find(DS)
    fs.invalidate_cache(f"{DS}/sub-01")
    n = len(server["queries"])
    assert fs.find(f"{DS}/sub-01/anat") == [
        f"{DS}/sub-01/anat/sub-01_T1w.json",
        f"{DS}/sub-01/anat/sub-01_T1w.nii.gz"]
    assert len(server["queries"]) == n + 3  # root, sub-01, anat tree
