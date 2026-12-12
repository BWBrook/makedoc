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


class _LocatedMapping(dict):
    """Only requested by show --origins. Never stored in a build profile."""


class _OriginLoader(_UniqueKeyLoader):
    def compose_mapping_node(self, anchor):
        node = super().compose_mapping_node(anchor)
        node.direct = {id(key) for key, _ in node.value}
        return node

    def located_map(self, node):
        result = _LocatedMapping()
        yield result
        result.update(self.construct_mapping(node))
        # construct_mapping has flattened the merges in precedence order.
        result.origins = {}
        for key, _ in node.value:
            label = self.construct_object(key)
            origin = "merge"
            if id(key) in node.direct:
                origin = "override" if label in result.origins else "profile"
            result.origins[label] = origin


_OriginLoader.add_constructor("tag:yaml.org,2002:map", _OriginLoader.located_map)


def load_yaml(path: Path, *, origins: bool = False) -> object:
    if not path.is_file():
        raise ValueError(f"Expected a YAML file: {path}")
    try:
        with path.open(encoding="utf-8") as handle:
            return yaml.load(handle, Loader=_OriginLoader if origins else _UniqueKeyLoader)
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ValueError(f"Cannot read YAML file {path}: {exc}") from exc
