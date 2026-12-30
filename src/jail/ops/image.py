"""The sandbox image: the fingerprint jail builds it with and checks it against."""

from __future__ import annotations

from collections.abc import Mapping

from jail.agents import image_file_names
from jail.config import Config
from jail.docker import context_hash, image_labels, image_problems, read_image_files
from jail.paths import Environment


def image_fingerprint(
    env: Environment, config: Config, image_files: Mapping[str, bytes] | None = None
) -> str:
    """The fingerprint of everything that changes the image built for this user."""
    files = read_image_files(image_file_names()) if image_files is None else image_files
    return context_hash(files, config.image_build.extra_packages, env.uid, env.gid)


def image_status(env: Environment, config: Config) -> tuple[dict[str, str] | None, list[str]]:
    """The configured image's labels (None if it is missing) and why it can't be used."""
    labels = image_labels(config.image)
    problems = image_problems(labels, image_fingerprint(env, config), env.uid, env.gid)
    return labels, problems
