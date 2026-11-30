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
    sub = next(i for i in root if i["type"] == "directory")
    assert fs.ls(sub["name"])  # `tree` argument works
    found = fs.find(sub["name"])  # `recursive` + filename convention
    assert found and all(p.startswith(sub["name"] + "/") for p in found)
    nii = next(p for p in found if p.endswith(".nii.gz"))
    info = fs.info(nii)
    assert info["size"] > 0 and info["urls"]
    assert len(fs.cat_file(nii, start=0, end=4)) == 4
    assert fs.ls("ds000001")[0]["name"].startswith("ds000001@")
