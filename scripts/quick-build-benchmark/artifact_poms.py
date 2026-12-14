"""Sanitized structural POM records for build evidence (Python standard library)."""
from collections import Counter
import hashlib
import json
import re
from urllib.parse import urlsplit, urlunsplit
import xml.etree.ElementTree as ET

MAVEN_NS = 'http://maven.apache.org/POM/4.0.0'
SENSITIVE = re.compile(r'password|passwd|passphrase|pwd|secret|token|credential|api.?key|access.?key|private.?key|authorization|authentication|user.?name', re.I)
URL = re.compile(r'[A-Za-z][A-Za-z0-9+.-]*://[^\s<>"\']+')
ASSIGNMENT = re.compile(r'((?:password|passwd|secret|token|api.?key|access.?key|private.?key)\s*[=:]\s*)[^\s;&]+', re.I)
VARIABLE = re.compile(r'\$\{([^}]+)\}')


def _sha(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode('utf-8')).hexdigest()


def _local(tag):
    return tag.rsplit('}', 1)[-1]


def _tag(tag):
    prefix = '{' + MAVEN_NS + '}'
    return tag[len(prefix):] if tag.startswith(prefix) else tag


def _child(element, name):
    return next((child for child in element if _local(child.tag) == name), None)


def _text(element, name):
    child = _child(element, name)
    return (child.text or '').strip() if child is not None else ''


def _safe_url(match):
    value = match.group(0)
    try:
        parts = urlsplit(value)
        return urlunsplit((parts.scheme, parts.netloc.rsplit('@', 1)[-1], parts.path,
                           '[REDACTED]' if parts.query else '',
                           '[REDACTED]' if parts.fragment else ''))
    except ValueError:
        value = re.sub(r'(?<=://)[^/?#]*@', '', value)
        return re.sub(r'[?#].*', '?[REDACTED]', value)


def _display(value, sensitive=False):
    if sensitive and value:
        return '[REDACTED]'
    return ASSIGNMENT.sub(lambda match: match.group(1) + '[REDACTED]', URL.sub(_safe_url, value))


def _component(element):
    tag = _tag(element.tag)
    local = _local(element.tag)
    if local in {'profile', 'execution', 'repository', 'pluginRepository'}:
        identity = _text(element, 'id')
        if identity:
            return tag + '[id=' + json.dumps(_display(identity)) + ']'
    if local in {'plugin', 'dependency', 'extension', 'exclusion'}:
        group = _text(element, 'groupId')
        if not group and local == 'plugin':
            group = 'org.apache.maven.plugins'
        artifact = _text(element, 'artifactId')
        if artifact:
            identity = group + ':' + artifact
            if local == 'dependency':
                identity += ':' + (_text(element, 'type') or 'jar') + ':' + _text(element, 'classifier')
            return tag + '[ga=' + json.dumps(_display(identity)) + ']'
    if local == 'property':
        identity = element.get('name') or element.get('key') or _text(element, 'name') or _text(element, 'key')
        if identity:
            return tag + '[name=' + json.dumps(_display(identity)) + ']'
    return tag


def _escape(value):
    return value.replace('~', '~0').replace('/', '~1')


def _coordinates(root):
    parent = _child(root, 'parent')
    props = _child(root, 'properties')
    properties = {_local(child.tag): (child.text or '').strip() for child in props} if props is not None else {}
    raw = {'group_id': _text(root, 'groupId') or (_text(parent, 'groupId') if parent is not None else ''),
           'artifact_id': _text(root, 'artifactId'),
           'version': _text(root, 'version') or (_text(parent, 'version') if parent is not None else '')}
    for key, value in [('groupId', raw['group_id']), ('artifactId', raw['artifact_id']), ('version', raw['version'])]:
        properties['project.' + key] = value
        properties['pom.' + key] = value

    def resolve(value):
        for _ in range(16):
            updated = VARIABLE.sub(lambda match: properties.get(match.group(1), match.group(0)), value)
            if updated == value:
                break
            value = updated
        return _display(value) if value and not VARIABLE.search(value) else None

    return {key: resolve(value) for key, value in raw.items()}


def pom_record(data: bytes) -> dict:
    """Return raw SHA, resolvable coordinates, and ordered sanitized structural nodes.

    Exact text/attribute hashes remain in each node, including redacted values.
    Whitespace-only layout, comments and XML serialization are represented by the
    raw file SHA rather than generating noisy structural changes.
    """
    root = ET.fromstring(data)
    nodes = {}

    def visit(element, path, inherited_sensitive=False):
        key_name = element.get('name') or element.get('key') or ((_text(element, 'name') or _text(element, 'key')) if _local(element.tag) == 'property' else '')
        sensitive = inherited_sensitive or bool(SENSITIVE.search(_local(element.tag))) or bool(SENSITIVE.search(key_name))
        value = (element.text or '').strip()
        attributes = {}
        for key, attribute in sorted(element.attrib.items()):
            hide = bool(SENSITIVE.search(_local(key))) or (sensitive and _local(key) not in {'name', 'key', 'id'})
            attributes[_tag(key)] = {'value': _display(attribute, hide), 'sha256': _sha(attribute)}
        components = [_component(child) for child in element]
        counts = Counter(components)
        seen = Counter()
        children = []
        for child, component in zip(element, components):
            seen[component] += 1
            suffix = '#' + str(seen[component]) if counts[component] > 1 else ''
            children.append((child, path + '/' + _escape(component) + suffix))
        nodes[path] = {'tag': _tag(element.tag), 'value': _display(value, sensitive),
                       'value_sha256': _sha(value), 'attributes': attributes,
                       'children': [child_path for _, child_path in children]}
        for child, child_path in children:
            visit(child, child_path, sensitive)

    visit(root, '/' + _escape(_tag(root.tag)))
    structural = json.dumps(nodes, sort_keys=True, separators=(',', ':'), ensure_ascii=True)
    return {'sha256': _sha(data), 'coordinates': _coordinates(root),
            'structural_sha256': _sha(structural), 'nodes': nodes}


def pom_diff(old: dict, new: dict) -> dict:
    """Return sanitized changed/added/removed structural paths with exact hashes."""
    before, after = old['nodes'], new['nodes']
    return {'old_sha256': old['sha256'], 'new_sha256': new['sha256'],
            'old_coordinates': old['coordinates'], 'new_coordinates': new['coordinates'],
            'raw_equal': old['sha256'] == new['sha256'],
            'structure_equal': old['structural_sha256'] == new['structural_sha256'],
            'removed': [{'path': name, 'old': before[name]} for name in sorted(before.keys() - after.keys())],
            'added': [{'path': name, 'new': after[name]} for name in sorted(after.keys() - before.keys())],
            'changed': [{'path': name, 'old': before[name], 'new': after[name]}
                        for name in sorted(before.keys() & after.keys()) if before[name] != after[name]]}
