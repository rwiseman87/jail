"""Forward named host environment variables (API keys, for example) into the container.

Values returned here are only ever placed in the environment of the docker
child process. They must never be printed, logged, or written to disk.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence


class MissingEnvError(Exception):
    """A pass_env variable is not set in the host environment."""


def resolve_pass_env(names: Sequence[str], host_env: Mapping[str, str]) -> dict[str, str]:
    """Collect the project's pass_env values from the host environment."""
    missing = [name for name in names if not host_env.get(name)]
    if missing:
        raise MissingEnvError(
            "unset host environment variables (project pass_env): " + ", ".join(missing)
        )
    return {name: host_env[name] for name in names}
