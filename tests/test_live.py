"""Live test against openneuro.org (set OPENNEURO_LIVE=1)."""
import os

import pytest

from openneurofs import OpenNeuroFileSystem

pytestmark = pytest.mark.skipif(os.environ.get("OPENNEURO_LIVE") != "1",
                                reason="set OPENNEURO_LIVE=1")


def test_live():
    fs = OpenNeuroFileSystem(skip_instance_cache=True)
    root = fs.ls("ds000001@1.0.0")
    names = {i["name"] for i in root}
    assert "ds000001@1.0.0/dataset_description.json" in names
    sub = next(i for i in root if i["name"].endswith("/sub-01"))
    assert fs.ls(sub["name"])  # `tree` argument works
    found = fs.find(sub["name"])  # `recursive` + filename convention
    assert found and all(p.startswith(sub["name"] + "/") for p in found)
    nii = next(p for p in found if p.endswith(".nii.gz"))
    info = fs.info(nii)
    assert info["size"] > 0 and info["urls"]
    assert len(fs.cat_file(nii, start=0, end=4)) == 4
    assert fs.ls("ds000001")[0]["name"].startswith("ds000001@")


def test_live_find_and_digests():
    fs = OpenNeuroFileSystem(skip_instance_cache=True)
    ds = "ds000001@1.0.0"
    found = fs.find(f"{ds}/sub-01")
    assert f"{ds}/sub-01/anat/sub-01_T1w.nii.gz" in found
    assert all(p.startswith(f"{ds}/sub-01/") for p in found)
    info = fs.info(f"{ds}/sub-01/anat/sub-01_T1w.nii.gz")
    assert info["annexed"] and info["md5"] in info["id"]  # digest from `id`
    withdirs = fs.find(f"{ds}/sub-01", withdirs=True, detail=True)
    for d in ("anat", "func"):
        assert withdirs[f"{ds}/sub-01/{d}"]["type"] == "directory"
    # The recursive root listing has no directory entries (handled either
    # way): directories only appear, implied, with withdirs=True.
    root = fs.find(ds, detail=True)
    assert all(i["type"] == "file" for i in root.values())
    assert f"{ds}/sub-01/func" in fs.find(ds, withdirs=True)


def test_live_info_after_find(monkeypatch):
    from openneurofs import _graphql as gql
    calls = []
    real = gql.query

    async def counting(*args, **kwargs):
        calls.append(args)
        return await real(*args, **kwargs)

    monkeypatch.setattr(gql, "query", counting)
    fs = OpenNeuroFileSystem(skip_instance_cache=True)
    found = fs.find("ds000001@1.0.0/sub-01", detail=True)
    n = len(calls)
    for p, i in found.items():
        assert fs.info(p) == i
    fs.info("ds000001@1.0.0/sub-01/anat")
    assert len(calls) == n
