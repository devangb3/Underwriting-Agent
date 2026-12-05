"""Versioned carrier decision policies loaded from prompt files."""

import re
from dataclasses import dataclass
from pathlib import Path

POLICIES_DIR = Path(__file__).parent / "prompts" / "policies"
DEFAULT_POLICY_VERSION = "P1"
_VERSION_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


class PolicyError(ValueError):
    """The requested recommendation policy is unknown or invalid."""


@dataclass(frozen=True)
class Policy:
    version: str
    instructions: str

    def __post_init__(self) -> None:
        if not self.version.strip():
            raise PolicyError("Policy version must be non-empty.")
        if not self.instructions.strip():
            raise PolicyError("Policy instructions must be non-empty.")


def load_policy(version: str, policies_dir: Path = POLICIES_DIR) -> Policy:
    if not _VERSION_PATTERN.match(version):
        raise PolicyError(f"Invalid policy version: {version}")
    path = policies_dir / f"{version}.txt"
    if not path.is_file():
        raise PolicyError(f"Unknown policy version: {version}")
    return Policy(version=version, instructions=path.read_text(encoding="utf-8"))


def default_policy() -> Policy:
    return load_policy(DEFAULT_POLICY_VERSION)
