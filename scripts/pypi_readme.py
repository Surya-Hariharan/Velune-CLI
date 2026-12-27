"""Give PyPI the README with full image addresses.

README.md points at docs/assets/ so the pictures show in editors and on every GitHub branch.
PyPI has no repository to resolve those paths against.
"""

from pathlib import Path

from hatchling.metadata.plugin.interface import MetadataHookInterface

ASSETS = "https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/docs/assets/"


class PyPIReadme(MetadataHookInterface):
    def update(self, metadata):
        text = (Path(self.root) / "README.md").read_text(encoding="utf-8")
        metadata["readme"] = {
            "content-type": "text/markdown",
            "text": text.replace('src="docs/assets/', f'src="{ASSETS}'),
        }
