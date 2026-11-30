# openneurofs
An fsspec filesystem for OpenNeuro

## Install

```sh
pip install openneurofs          # or openneurofs[auth] for keyring support
```

## Usage

```python
import fsspec

with fsspec.open("openneuro://ds000001@1.0.0/README") as f:
    print(f.read().decode())

fs = fsspec.filesystem("openneuro")
fs.ls("ds000001@1.0.0/sub-01")
fs.find("ds000001@1.0.0/sub-01")           # one recursive query
fs.glob("ds000001@1.0.0/sub-*/anat/*.nii.gz")
fs.info("ds000001@1.0.0/sub-01/anat/sub-01_T1w.nii.gz")  # size, urls, sha256
fs.cat_file("ds000001@1.0.0/README", start=0, end=10)
```

## URL format

`openneuro://<dataset>[@<tag>|@draft]/<path>`

- `dataset@tag` acts as the bucket.
- Without a tag, the latest snapshot is resolved once per dataset (per
  filesystem instance) and cached; returned paths carry the resolved tag.
- `tag=` (storage option) sets the tag for paths without one; a path with a
  different tag raises `ValueError`.
- `url=` selects another instance (default `https://openneuro.org/crn/graphql`).
- The filesystem is read-only.

## Authentication

Needed for drafts and private datasets. The token is taken from `token=`,
then `$OPENNEURO_API_KEY`, then the keyring (service `openneuro`, user `key`;
requires the `auth` extra). It is sent as `Authorization: Bearer <token>`.

## Caveats

The GraphQL queries (all in `openneurofs/_queries.py`) follow the public docs
and still have to be confirmed against the live API: the `tree` and
`recursive` arguments of `files`, the `key` field, the draft query, the
filenames returned by recursive listings, and the fallback download URLs.
Run `OPENNEURO_LIVE=1 pytest tests/test_live.py` to check.
