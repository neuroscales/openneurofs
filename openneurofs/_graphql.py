"""Minimal GraphQL client and response parsing."""
from __future__ import annotations

import json
import re

import aiohttp

from . import _queries as Q

ANNEX_KEY = re.compile(
    r"^(?P<backend>SHA256E?|SHA512E?|SHA1E?|MD5E?)"
    r"-s(?P<size>\d+)(?:-[^-]+)*--(?P<hash>[0-9a-fA-F]+)"
)
_ALGO = {"SHA256": "sha256", "SHA512": "sha512", "SHA1": "sha1", "MD5": "md5"}


class OpenNeuroError(OSError):
    """An error returned by the OpenNeuro API."""


def digests_from_annex_key(key: str | None) -> dict[str, str]:
    """`SHA256E-s123--abcd.nii.gz` -> {"sha256": "abcd"}."""
    match = ANNEX_KEY.match(key or "")
    if not match:
        return {}
    return {_ALGO[match["backend"].rstrip("E")]: match["hash"].lower()}


def _args(tree: str | None, recursive: bool) -> str:
    args = []
    if tree:
        args.append(f"tree: {json.dumps(tree)}")
    if recursive:
        args.append("recursive: true")
    return f"({', '.join(args)})" if args else ""


async def query(session: aiohttp.ClientSession, url: str,
                token: str | None, text: str) -> dict:
    """Run a query and return its `data`."""
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    async with session.post(url, json={"query": text}, headers=headers) as r:
        r.raise_for_status()
        body = await r.json(content_type=None)
    if body.get("errors"):
        raise OpenNeuroError(
            "; ".join(str(e.get("message", e)) for e in body["errors"])
        )
    return body.get("data") or {}


async def latest_tag(session, url, token, dataset: str) -> str:
    data = await query(session, url, token,
                       Q.LATEST_TAG.format(dataset=json.dumps(dataset)))
    snap = (data.get("dataset") or {}).get("latestSnapshot")
    if not snap:
        raise FileNotFoundError(f"No snapshot for dataset {dataset}")
    return snap["tag"]


async def files(session, url, token, dataset: str, tag: str,
                tree: str | None = None, recursive: bool = False) -> list:
    """List files of a snapshot (or of the draft if `tag == "draft"`)."""
    args = _args(tree, recursive)
    ds = json.dumps(dataset)
    if tag == "draft":
        data = await query(session, url, token,
                           Q.DRAFT_FILES.format(dataset=ds, args=args))
        node = (data.get("dataset") or {}).get("draft")
    else:
        data = await query(session, url, token, Q.SNAPSHOT_FILES.format(
            dataset=ds, tag=json.dumps(tag), args=args))
        node = data.get("snapshot")
    if node is None:
        raise FileNotFoundError(f"{dataset}@{tag}")
    return node.get("files") or []
