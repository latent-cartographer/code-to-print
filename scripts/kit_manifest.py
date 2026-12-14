"""Build or verify a portable, offline Code-to-Print package inventory (Python 3.11+).

The manifest detects changes since the recorded build. It is not a digital signature
or a judgment about printable geometry. No linked URLs are fetched.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import ntpath
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import tempfile
from unicodedata import normalize
from urllib.parse import unquote, urlsplit


NAME = "manifest.json"
MARKDOWN = (".md", ".markdown", ".mdown")
ARTIFACT = re.compile(
    r"\.(?:3mf|stl|gcode|obj|glb|gltf|step|stp|ply|json|ini|cfg|ya?ml|csv|tsv|txt|md|markdown|"
    r"pdf|html?|zip|png|jpe?g|svg|webp|gif|mp4|mov|webm|wav|mp3)(?:[?#].*)?$", re.I)
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
CODE = re.compile(r"(?<!`)(`+)([^\n]*?)\1(?!`)")
TITLE = re.compile(r"""\s+(?:"[^"]*"|'[^']*'|\([^()]*\))$""")


def _inline_target(text, start):
    # Allow parentheses in file names, escaped punctuation and link titles.
    depth = 1
    escaped = False
    for pos in range(start, len(text)):
        c = text[pos]
        if escaped:
            escaped = False
        elif c == "\\":
            escaped = True
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return TITLE.sub("", text[start:pos].strip())
    raise ValueError("unterminated Markdown link")


def _references(text):
    # A fenced code example is not a list of deliverables.
    lines = []
    fence = ""
    for line in text.splitlines():
        mark = FENCE.match(line)
        if fence:
            if mark and mark[1].startswith(fence) and not line[mark.end():].strip():
                fence = ""
        elif mark:
            fence = mark[1]
        else:
            lines.append(line)
    text = "\n".join(lines)
    for m in CODE.finditer(text):
        value = m[2].strip()
        # A code-formatted link label can be shorter than the actual relative path.
        if re.match(r"\]\s*[\[(]", text[m.end():]):
            continue
        if not value.startswith(("-", "python ", "python3 ", "uv ", "node ")) and (
                ARTIFACT.search(value) or value.endswith("/") or value.startswith(("../", "./", "/"))):
            yield value
    text = CODE.sub("", text)
    for m in re.finditer(r"(?<!\\)\]\(", text):
        yield _inline_target(text, m.end())
    for m in re.finditer(r"(?m)^ {0,3}\[[^\]\n]+\]:[ \t]*\n?[ \t]*(<[^>\n]+>|\S+)", text):
        yield m[1]


def _resolve(source, raw, files, directories):
    value = html.unescape(raw.removeprefix("<").removesuffix(">"))
    value = re.sub(r"\\([() ])", r"\1", value)
    parsed = urlsplit(value)
    if parsed.scheme in {"http", "https", "ftp", "ftps"} and parsed.netloc:
        return None
    if parsed.scheme in {"mailto", "tel"}:
        return None
    local = normalize("NFC", unquote(parsed.path, errors="strict"))
    if parsed.scheme or parsed.netloc or local.startswith(("/", "~/")) or "\\" in local or ":" in local:
        raise ValueError(f"non-portable path {raw!r}")
    if not local:  # Same-document anchor or query.
        return None
    parts = list(PurePosixPath(source).parent.parts)
    components = PurePosixPath(local).parts
    for i, part in enumerate(components):
        if part == "..":
            if not parts:
                raise ValueError(f"path escapes package {raw!r}")
            parts.pop()
        else:
            parts.append(part)
        if i < len(components)-1 and "/".join(parts) not in directories:
            raise ValueError(f"missing local target {raw!r}")
    key = "/".join(parts)
    if key not in directories and (local.endswith("/") or key not in files):
        raise ValueError(f"missing local target {raw!r}")
    return key or "."


def _entries(root, prefix=""):
    names = set()
    for path in sorted(root.iterdir()):
        name = normalize("NFC", path.name)
        key = prefix + name
        if path.is_symlink():
            raise ValueError(f"symbolic link in package: {key}")
        reserved = ntpath.isreserved(name) if hasattr(ntpath, "isreserved") else PureWindowsPath(name).is_reserved()
        if (name.casefold() in names or re.search(r'[<>:"\\|?*\x00-\x1f]', name)
                or name.endswith((" ", ".")) or reserved
                or (key.casefold() == NAME and key != NAME)):
            raise ValueError(f"ambiguous or non-portable name: {key}")
        names.add(name.casefold())
        if path.is_dir() and key != NAME:
            yield key, None
            yield from _entries(path, key+"/")
        elif not path.is_file():
            raise ValueError(f"expected regular file: {key}")
        elif key != NAME and name != ".DS_Store":
            yield key, path


def inspect(root: Path) -> dict:
    """Read-only scan. Validate local links against exact case even on macOS."""
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("package root must be a directory, not a symbolic link")
    files, documents, directories = {}, {}, {""}
    try:
        for key, path in _entries(root):
            if path is None:
                directories.add(key)
                continue
            with path.open("rb") as stream:
                if path.suffix.lower() in MARKDOWN:
                    raw = stream.read()
                    documents[key] = raw.decode("utf-8-sig")
                    digest = hashlib.sha256(raw)
                else:
                    digest = hashlib.sha256()
                    for block in iter(lambda: stream.read(1 << 20), b""):
                        digest.update(block)
            files[key] = dict(bytes=path.stat().st_size, sha256=digest.hexdigest())
    except OSError as exc:
        raise ValueError(f"cannot read package: {exc}") from exc
    if not files:
        raise ValueError("empty package")
    links = []
    targets = set(files) | {NAME}
    for source, text in documents.items():
        try:
            refs = {_resolve(source, raw, targets, directories) for raw in _references(text)}
        except ValueError as exc:
            raise ValueError(f"{source}: {exc}") from exc
        links.extend(dict(source=source, target=t) for t in sorted(refs - {None}))
    return dict(format="code-to-print-kit/1", file_count=len(files),
                total_bytes=sum(x["bytes"] for x in files.values()), files=files,
                markdown_count=len(documents), local_link_count=len(links), local_links=links)


def build(root: Path) -> dict:
    """Replace the root inventory atomically, only after validating the package."""
    root = Path(root)
    data = inspect(root)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=root, mode="w", encoding="utf-8", delete=False) as stream:
            temp = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
        temp.replace(root/NAME)
    except OSError as exc:
        raise ValueError(f"cannot write {NAME}: {exc}") from exc
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return data


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"duplicate manifest key: {key}")
        result[key] = value
    return result


def verify(root: Path) -> dict:
    """Recompute the full inventory. Never open a path supplied by the manifest."""
    actual = inspect(root)
    try:
        saved = json.loads((Path(root)/NAME).read_text(encoding="utf-8"), object_pairs_hook=_unique)
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read {NAME}: {exc}") from exc
    if not isinstance(saved, dict) or not isinstance(saved.get("files"), dict):
        raise ValueError(f"invalid {NAME}")
    expected, found = saved["files"], actual["files"]
    for key in sorted(set(expected) | set(found)):
        if key not in expected:
            raise ValueError(f"unrecorded file: {key}")
        if key not in found:
            raise ValueError(f"missing file: {key}")
        if expected[key] != found[key]:
            raise ValueError(f"file changed: {key}")
    # Strict JSON typing, including booleans versus integers.
    if json.dumps(saved, sort_keys=True) != json.dumps(actual, sort_keys=True):
        raise ValueError("manifest metadata mismatch")
    return actual


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("build", "verify"))
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    try:
        result = (build if args.mode == "build" else verify)(args.root)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps({key: result[key] for key in ("file_count", "total_bytes", "markdown_count", "local_link_count")}))


if __name__ == "__main__":
    main()
