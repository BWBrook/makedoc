"""Read manuscript YAML without silently overwriting repeated keys."""

from pathlib import Path

import yaml


class _UniqueKeyLoader(yaml.SafeLoader):
    def compose_mapping_node(self, anchor):
        # Check each original mapping before PyYAML expands << merges and overrides.
        node = super().compose_mapping_node(anchor)
        seen = {}
        for key, _ in node.value:
            if not isinstance(key, yaml.ScalarNode) or key.tag == "tag:yaml.org,2002:merge":
                continue
            name = key.value if key.tag == "tag:yaml.org,2002:value" else self.construct_object(key)
            mark = key.start_mark
            if name in seen:
                raise ValueError(
                    f"{mark.name}:{mark.line + 1}: duplicate YAML key {key.value!r} "
                    f"(first defined on line {seen[name]})."
                )
            seen[name] = mark.line + 1
        return node


def load_yaml(path: Path) -> object:
    if not path.is_file():
        raise ValueError(f"Expected a YAML file: {path}")
    try:
        with path.open(encoding="utf-8") as handle:
            return yaml.load(handle, Loader=_UniqueKeyLoader)
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ValueError(f"Cannot read YAML file {path}: {exc}") from exc
