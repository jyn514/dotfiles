"""Read the native TicGit source declared by the proxy's Cargo manifest."""
from pathlib import Path
import re
import tomllib


def native_source(manifest: Path) -> tuple[str, str]:
    with manifest.open('rb') as stream:
        dependency = tomllib.load(stream)['dependencies']['ticgit']
    if not isinstance(dependency, dict):
        raise ValueError(f'{manifest}: dependencies.ticgit must be a git dependency')
    url, revision = dependency.get('git'), dependency.get('rev')
    if not isinstance(url, str) or not url or not isinstance(revision, str) or re.fullmatch(r'[0-9a-f]{40}', revision) is None:
        raise ValueError(f'{manifest}: dependencies.ticgit must have a git URL and full lowercase commit rev')
    return url, revision
