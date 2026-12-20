"""The one list of "Your setup" fields: rough buckets only, each also accepting `unknown`.

The API validates against it, the page renders the README pickers from it and the report
labels its counts with it. Nothing finer than a bucket is ever asked or stored.
"""

from __future__ import annotations

UNKNOWN = "unknown"

# field -> (question, {slug: label}); `unknown` is added to every field below.
_FIELDS: dict[str, tuple[str, dict[str, str]]] = {
    "install_tier": (
        "Which install tier?",
        {
            "basic": "basic (CPU only, no models)",
            "gpu": "gpu (light models)",
            "full": "full (light models plus an LLM)",
        },
    ),
    "music_generation": (
        "Do your films get generated music?",
        {"yes": "Yes", "no": "No, bundled or my own tracks"},
    ),
    "cpu_cores": (
        "CPU cores",
        {"le4": "4 or fewer", "5_8": "5 to 8", "9_16": "9 to 16", "gt16": "more than 16"},
    ),
    "gpu": (
        "Hardware acceleration",
        {
            "apple": "Apple Silicon (VideoToolbox, Metal)",
            "nvidia": "NVIDIA (NVENC, CUDA)",
            "intel": "Intel (Quick Sync, VAAPI)",
            "amd": "AMD (AMF, VAAPI)",
            "other": "Something else",
            "none": "None, CPU only",
        },
    ),
    "ram": (
        "RAM",
        {
            "le8": "8 GB or less",
            "9_16": "9 to 16 GB",
            "17_32": "17 to 32 GB",
            "33_64": "33 to 64 GB",
            "gt64": "more than 64 GB",
        },
    ),
    "runs_on": (
        "How does it run?",
        {
            "docker": "In Docker or a container",
            "macos": "macOS",
            "linux": "Linux",
            "windows": "Windows",
            "other": "Something else",
        },
    ),
}

SETUP_FIELDS: dict[str, tuple[str, dict[str, str]]] = {
    name: (question, {**options, UNKNOWN: "I don't know"})
    for name, (question, options) in _FIELDS.items()
}

# The first survey asked "A usable GPU?" (yes/no) in this same column. Those rows stay as they
# are; the report reads them through these two tables: an old "no" is today's "none", an old
# "yes" is its own bucket because the type was not asked.
LEGACY_ALIASES: dict[str, dict[str, str]] = {"gpu": {"no": "none"}}
LEGACY_LABELS: dict[str, dict[str, str]] = {"gpu": {"yes": "yes (type not asked)"}}

SETUP_SLUGS: dict[str, frozenset[str]] = {
    name: frozenset(options) for name, (_, options) in SETUP_FIELDS.items()
}
