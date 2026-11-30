"""GraphQL query strings (all of them, so they are easy to fix).

Field and argument names follow https://openneuro.readthedocs.io/api.html
and must be confirmed against the live API (see the live test).
"""

FILE_FIELDS = "id key filename directory size annexed urls"

LATEST_TAG = (
    "query {{ dataset(id: {dataset}) {{ latestSnapshot {{ tag }} }} }}"
)

SNAPSHOT_FILES = (
    "query {{ snapshot(datasetId: {dataset}, tag: {tag}) "
    "{{ files{args} {{ " + FILE_FIELDS + " }} }} }}"
)

DRAFT_FILES = (
    "query {{ dataset(id: {dataset}) "
    "{{ draft {{ files{args} {{ " + FILE_FIELDS + " }} }} }} }}"
)
