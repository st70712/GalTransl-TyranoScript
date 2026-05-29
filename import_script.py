#!/usr/bin/env python3
"""
TyranoScript Text Importer
Imports translated text back into TyranoScript .ks files.

Author: GalTransl-TyranoScript Project
"""

import json
import re
import argparse
import shutil
import unicodedata
from pathlib import Path
from dataclasses import dataclass
from typing import Optional


# Regex patterns
INLINE_TAG_PATTERN = re.compile(r'\[[^\]]+\]')
EXPRESSION_PATTERN = re.compile(r'^&|^f\.|^sf\.|^tf\.')
LOCATION_PATTERN = re.compile(r'^Line(\d+)(?:/(.+))?$')

TAG_TRANSLATION_TYPES = {
    'glink': ('text', 'glink.text'),
    'title': ('name', 'title.name'),
    'chara_new': ('jname', 'chara_new.jname'),
    'jname_config': ('jname', 'jname_config.jname'),
    'button': ('hint', 'button.hint'),
    'ptext': ('text', 'ptext.text'),
    'mtext': ('text', 'mtext.text'),
    'dialog': ('text', 'dialog.text'),
    'savesnap': ('title', 'savesnap.title'),
    'pushlog': ('text', 'pushlog.text'),
}

DISPLAY_STRIP_TAGS = {'l', 'p', 'r', 'cm', 'er', 'wait', 'hidemessage'}
DEFAULT_DIALOG_WRAP_WIDTH = 32
DEFAULT_DIALOG_LINES_PER_PAGE = 2
NO_LINE_START_CHARS = set('\u3001\u3002\uff0c\uff0e\uff1f\uff01\uff1b\uff1a\u2026,.;:!?)]}\u300d\u300f\u3011')
BREAK_AFTER_CHARS = set('\u3001\u3002\uff0c\uff1f\uff01\uff1b\uff1a,.;:!?')


def find_tags_in_line(line: str) -> list[tuple[int, int, str]]:
    """
    Find all [...] tags in a line, properly handling quoted params with ] inside.
    Returns list of (start, end, tag_content) tuples.
    """
    tags = []
    i = 0
    while i < len(line):
        if line[i] == '[':
            j = i + 1
            in_dquote = False
            in_squote = False
            while j < len(line):
                c = line[j]
                if c == '"' and not in_squote:
                    in_dquote = not in_dquote
                elif c == "'" and not in_dquote:
                    in_squote = not in_squote
                elif c == ']' and not in_dquote and not in_squote:
                    tags.append((i, j + 1, line[i+1:j]))
                    i = j
                    break
                j += 1
            else:
                break
        i += 1
    return tags


def parse_tag_params(tag_content: str) -> tuple[str, dict]:
    """Parse a tag into (name, params)."""
    param_pattern = re.compile(r'(\w+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|(\S+))')
    parts = tag_content.strip().split(None, 1)
    tag_name = parts[0]
    params = {}
    if len(parts) > 1:
        for m in param_pattern.finditer(parts[1]):
            key = m.group(1)
            value = m.group(2) if m.group(2) is not None else \
                    m.group(3) if m.group(3) is not None else m.group(4)
            params[key] = value
    return tag_name, params


def replace_tag_param(line: str, tag_name_target: str, param_name: str,
                      old_value: str, new_value: str) -> str:
    """
    Replace a specific parameter value in a tag on a line.
    Handles quoted values with special characters.
    """
    tags = find_tags_in_line(line)
    for start, end, tag_content in tags:
        name, params = parse_tag_params(tag_content)
        if name.lower() == tag_name_target.lower() and params.get(param_name) == old_value:
            # Rebuild the tag with the new value
            # Find and replace the param value in the original tag content
            tag_str = line[start:end]
            # Pattern to find the specific param in the tag
            # Match param_name = "old_value" or param_name=old_value
            escaped_old = re.escape(old_value)
            patterns = [
                (f'{param_name}="{escaped_old}"', f'{param_name}="{new_value}"'),
                (f"{param_name}='{escaped_old}'", f"{param_name}='{new_value}'"),
                (f'{param_name}={escaped_old}', f'{param_name}="{new_value}"'),
            ]
            new_tag = tag_str
            for old_pat, new_pat in patterns:
                new_tag_candidate = re.sub(old_pat, new_pat, new_tag, count=1)
                if new_tag_candidate != new_tag:
                    new_tag = new_tag_candidate
                    break
            line = line[:start] + new_tag + line[end:]
            break
    return line


def split_trailing_display_tags(text: str) -> tuple[str, str]:
    """Split text into body and trailing Tyrano display-control tags."""
    body = text.rstrip()
    trailing_tags = []

    while body:
        tags = find_tags_in_line(body)
        if not tags:
            break

        start, end, tag_content = tags[-1]
        if end != len(body):
            break

        tag_name = tag_content.strip().split(None, 1)[0].split('/')[0].lower()
        if tag_name not in DISPLAY_STRIP_TAGS:
            break

        trailing_tags.insert(0, body[start:end])
        body = body[:start].rstrip()

    return body, ''.join(trailing_tags)


def display_tags_contain(tags: str, tag_name: str) -> bool:
    """Return True if a display-tag suffix contains a specific tag."""
    target = tag_name.lower()
    for _, _, tag_content in find_tags_in_line(tags):
        name = tag_content.strip().split(None, 1)[0].split('/')[0].lower()
        if name == target:
            return True
    return False


def iter_text_units(text: str):
    """Yield visible characters and inline tags without breaking tag syntax."""
    cursor = 0
    for start, end, _ in find_tags_in_line(text):
        for char in text[cursor:start]:
            yield char, char_display_width(char), False
        yield text[start:end], 0.0, True
        cursor = end

    for char in text[cursor:]:
        yield char, char_display_width(char), False


def char_display_width(char: str) -> float:
    """Approximate text width in full-width character units."""
    if char.isspace():
        return 0.5
    if unicodedata.east_asian_width(char) in {'F', 'W', 'A'}:
        return 1.0
    return 0.5


def visible_text_width(text: str) -> float:
    """Approximate visible text width while ignoring inline tag syntax."""
    return sum(width for _, width, _ in iter_text_units(text))


def wrap_text_line(line: str, max_width: int) -> list[str]:
    """Wrap one translated line, preserving inline Tyrano tags."""
    if max_width <= 0 or visible_text_width(line) <= max_width:
        return [line]

    wrapped = []
    current = ''
    current_width = 0.0

    for token, width, is_tag in iter_text_units(line):
        if is_tag:
            current += token
            continue

        if current and current_width + width > max_width and token not in NO_LINE_START_CHARS:
            wrapped.append(current.rstrip())
            current = ''
            current_width = 0.0

        current += token
        current_width += width

        if current_width >= max_width and token in BREAK_AFTER_CHARS:
            wrapped.append(current.rstrip())
            current = ''
            current_width = 0.0

    if current or not wrapped:
        wrapped.append(current.rstrip())

    return [line for line in wrapped if line] or ['']


def append_display_tags_once(line: str, tags: str) -> str:
    """Append display tags unless the translated line already has its own."""
    if not tags:
        return line

    _, existing_tags = split_trailing_display_tags(line)
    if existing_tags:
        return line
    return line.rstrip() + tags


def apply_page_limited_tags(lines: list[str], tags: str,
                            max_lines_per_page: int) -> list[str]:
    """Attach tags and split very long [p] pages into click-sized chunks."""
    if not lines:
        return [tags] if tags else []

    if (tags and display_tags_contain(tags, 'p') and
            max_lines_per_page > 0 and len(lines) > max_lines_per_page):
        result = []
        for start in range(0, len(lines), max_lines_per_page):
            group = lines[start:start + max_lines_per_page]
            result.extend(group[:-1])
            result.append(append_display_tags_once(group[-1], tags))
        return result

    result = list(lines)
    result[-1] = append_display_tags_once(result[-1], tags)
    return result


def format_translated_segment(translated_lines: list[str], trailing_tags: str,
                              wrap_width: int,
                              max_lines_per_page: int) -> list[str]:
    """Wrap translated lines and attach the source segment's display tags."""
    rendered = []
    has_explicit_display_tags = False

    for line in translated_lines:
        body, explicit_tags = split_trailing_display_tags(line)
        wrapped = wrap_text_line(body, wrap_width)
        if explicit_tags:
            has_explicit_display_tags = True
            wrapped = apply_page_limited_tags(
                wrapped, explicit_tags, max_lines_per_page)
        rendered.extend(wrapped)

    if trailing_tags and not has_explicit_display_tags:
        rendered = apply_page_limited_tags(
            rendered, trailing_tags, max_lines_per_page)

    return rendered


def add_display_tags_back(original_with_tags: str, translated: str,
                          wrap_width: int = DEFAULT_DIALOG_WRAP_WIDTH,
                          max_lines_per_page: int = DEFAULT_DIALOG_LINES_PER_PAGE) -> str:
    """
    Re-attach [p], [l], [r] etc. line-by-line from the original text.
    Also wraps long translated lines so a single page stays inside the box.
    """
    original_lines = original_with_tags.split('\n')
    source_trailing_tags = [
        split_trailing_display_tags(line)[1] for line in original_lines
    ]
    translated_lines = translated.split('\n')

    if len(translated_lines) == len(source_trailing_tags):
        restored = []
        for translated_line, trailing_tags in zip(translated_lines, source_trailing_tags):
            restored.extend(format_translated_segment(
                [translated_line], trailing_tags, wrap_width, max_lines_per_page))
        return '\n'.join(restored)

    if len(source_trailing_tags) == 1:
        return '\n'.join(format_translated_segment(
            translated_lines, source_trailing_tags[0], wrap_width, max_lines_per_page))

    if len(translated_lines) > len(source_trailing_tags):
        restored = []
        for idx, trailing_tags in enumerate(source_trailing_tags):
            if idx < len(source_trailing_tags) - 1:
                segment_lines = [translated_lines[idx]]
            else:
                segment_lines = translated_lines[idx:]
            restored.extend(format_translated_segment(
                segment_lines, trailing_tags, wrap_width, max_lines_per_page))
        return '\n'.join(restored)

    restored = []
    for idx, translated_line in enumerate(translated_lines):
        trailing_tags = source_trailing_tags[idx]
        if idx == len(translated_lines) - 1:
            remaining_tags = [tag for tag in source_trailing_tags[idx:] if tag]
            if remaining_tags:
                trailing_tags = remaining_tags[-1]
        restored.extend(format_translated_segment(
            [translated_line], trailing_tags, wrap_width, max_lines_per_page))
    return '\n'.join(restored)


def extract_preserved_inline_tags(text: str) -> set[tuple[str, tuple[tuple[str, str], ...]]]:
    """Extract inline tags that must be preserved in translations."""
    preserved_tags = set()

    for _, _, tag_content in find_tags_in_line(text):
        tag_name, params = parse_tag_params(tag_content)
        tag_lower = tag_name.lower()

        if tag_lower == 'ruby':
            preserved_tags.add((tag_lower, tuple(sorted(params.items()))))
        elif tag_lower == 'emb' and 'exp' in params:
            preserved_tags.add((tag_lower, (('exp', params['exp']),)))

    return preserved_tags


def format_inline_tag(tag: tuple[str, tuple[tuple[str, str], ...]]) -> str:
    """Format a normalized inline tag token back to a readable tag string."""
    tag_name, params = tag
    if not params:
        return f'[{tag_name}]'

    param_str = ' '.join(f'{key}="{value}"' for key, value in params)
    return f'[{tag_name} {param_str}]'


def strip_inline_display_tags(text: str) -> str:
    """Remove display-control tags the exporter omits from original text."""
    def replace_tag(match):
        tag_content = match.group(0)[1:-1].strip()
        if not tag_content:
            return match.group(0)
        tag_name = tag_content.split()[0].split('/')[0]
        if tag_name.lower() in DISPLAY_STRIP_TAGS:
            return ''
        return match.group(0)

    return INLINE_TAG_PATTERN.sub(replace_tag, text).strip()


def preview_text(text: str, max_len: int = 80) -> str:
    """Return a compact one-line preview for validation messages."""
    value = text.replace('\n', '\\n')
    if len(value) > max_len:
        return value[:max_len - 3] + '...'
    return value


def read_script_lines(file_path: Path) -> tuple[Optional[list[str]], Optional[str]]:
    """Read a .ks file using the same encodings accepted by the importer."""
    try:
        raw = file_path.read_bytes()
    except IOError as exc:
        return None, f"Cannot read source file: {exc}"

    if raw[:3] == b'\xef\xbb\xbf':
        raw = raw[3:]

    for encoding in ('utf-8', 'shift_jis'):
        try:
            content = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        return None, "Cannot decode source file as UTF-8 or Shift_JIS"

    line_ending = '\r\n' if '\r\n' in content else '\n'
    return content.split(line_ending), None


def resolve_source_path(game_dir: Path, source_file: str) -> Optional[Path]:
    """Resolve a JSON source path while keeping it inside the game directory."""
    try:
        game_root = game_dir.resolve()
        source_path = (game_root / source_file).resolve()
        source_path.relative_to(game_root)
    except (OSError, ValueError):
        return None
    return source_path


def extract_dialog_source_text(lines: list[str], line_idx: int) -> tuple[Optional[str], Optional[str]]:
    """Extract exported dialog text starting at a validated source line."""
    stripped = lines[line_idx].strip()
    if (not stripped or stripped.startswith(';') or stripped.startswith('*') or
        stripped.startswith('#') or stripped.startswith('[') or stripped.startswith('@')):
        return None, "Expected dialog text at location"

    text_lines = [stripped]
    j = line_idx + 1
    while j < len(lines):
        next_line = lines[j].strip()
        if (not next_line or next_line.startswith(';') or
            next_line.startswith('*') or next_line.startswith('#') or
            next_line.startswith('[') or next_line.startswith('@')):
            break
        text_lines.append(next_line)
        j += 1

    return strip_inline_display_tags('\n'.join(text_lines)), None


def extract_tag_source_text(line: str, loc_suffix: str) -> tuple[Optional[str], Optional[str]]:
    """Extract the tag parameter value referenced by a location suffix."""
    expected = None
    for tag_name, (param_key, suffix) in TAG_TRANSLATION_TYPES.items():
        if suffix == loc_suffix:
            expected = (tag_name, param_key)
            break

    if expected is None:
        return None, f"Unsupported tag location suffix: {loc_suffix}"

    expected_tag, expected_param = expected
    stripped = line.strip()
    work_line = stripped if not stripped.startswith('@') else '[' + stripped[1:] + ']'

    for _, _, tag_content in find_tags_in_line(work_line):
        tag_name, params = parse_tag_params(tag_content)
        if tag_name.lower() == expected_tag and expected_param in params:
            return strip_inline_display_tags(params[expected_param]), None

    return None, f"Tag parameter not found: {loc_suffix}"


def extract_entry_source_text(entry: dict, lines: list[str]) -> tuple[Optional[str], Optional[str]]:
    """Extract the current source text for a translation entry."""
    location = entry.get('location')
    if not isinstance(location, str):
        return None, "Missing or invalid location"

    match = LOCATION_PATTERN.match(location)
    if not match:
        return None, f"Unsupported location format: {location}"

    line_num = int(match.group(1))
    line_idx = line_num - 1
    if line_idx < 0 or line_idx >= len(lines):
        return None, f"Location line out of range: {location}"

    loc_suffix = match.group(2)
    if loc_suffix:
        return extract_tag_source_text(lines[line_idx], loc_suffix)
    return extract_dialog_source_text(lines, line_idx)


def validate_source_originals(entries: list[dict], game_dir: Path) -> tuple[int, list[str]]:
    """Check that each entry still matches the source .ks text at its location."""
    checked = 0
    issues = []
    file_cache: dict[str, tuple[Optional[list[str]], Optional[str]]] = {}

    for entry in entries:
        idx = entry.get('index', '?')
        source_file = entry.get('source_file')

        if 'original' not in entry:
            continue
        if not isinstance(source_file, str) or not source_file:
            issues.append(f"  [{idx}] Missing or invalid source_file")
            continue

        if source_file not in file_cache:
            source_path = resolve_source_path(game_dir, source_file)
            if source_path is None:
                file_cache[source_file] = (None, "Source file escapes game directory")
            elif not source_path.exists():
                file_cache[source_file] = (None, "Source file not found")
            else:
                file_cache[source_file] = read_script_lines(source_path)

        lines, file_error = file_cache[source_file]
        location = entry.get('location', '?')
        if file_error:
            issues.append(f"  [{idx}] {source_file}:{location}: {file_error}")
            continue
        if lines is None:
            issues.append(f"  [{idx}] {source_file}:{location}: Source file unavailable")
            continue

        actual, entry_error = extract_entry_source_text(entry, lines)
        if entry_error:
            issues.append(f"  [{idx}] {source_file}:{location}: {entry_error}")
            continue

        checked += 1
        expected = str(entry['original'])
        if actual != expected:
            issues.append(
                f"  [{idx}] {source_file}:{location}: Original mismatch "
                f"(expected \"{preview_text(expected)}\", found \"{preview_text(actual or '')}\")"
            )

    return checked, issues


class KSImporter:
    """Imports translated text back into .ks files."""

    def __init__(self, translation_map: dict, game_dir: Path,
                 dialog_wrap_width: int = DEFAULT_DIALOG_WRAP_WIDTH,
                 dialog_lines_per_page: int = DEFAULT_DIALOG_LINES_PER_PAGE):
        """
        Args:
            translation_map: {source_file: {location: {original, translated, context, ...}}}
            game_dir: Root game directory
        """
        self.translation_map = translation_map
        self.game_dir = game_dir
        self.dialog_wrap_width = dialog_wrap_width
        self.dialog_lines_per_page = dialog_lines_per_page
        self.stats = {'applied': 0, 'skipped': 0, 'missing': 0}

    def import_file(self, file_path: Path) -> Optional[str]:
        """
        Apply translations to a single .ks file.
        Returns modified content or None if no changes.
        """
        rel_path = str(file_path.relative_to(self.game_dir)).replace('\\', '/')
        file_translations = self.translation_map.get(rel_path)
        if not file_translations:
            return None

        try:
            raw = file_path.read_bytes()
        except IOError:
            return None

        # Detect encoding
        if raw[:3] == b'\xef\xbb\xbf':
            encoding = 'utf-8-sig'
            raw = raw[3:]
        else:
            encoding = 'utf-8'

        try:
            content = raw.decode(encoding)
        except UnicodeDecodeError:
            try:
                content = raw.decode('shift_jis')
                encoding = 'shift_jis'
            except (UnicodeDecodeError, LookupError):
                return None

        # Detect line ending
        if '\r\n' in content:
            line_ending = '\r\n'
        else:
            line_ending = '\n'

        lines = content.split(line_ending)
        output_lines = []
        modified = False
        in_iscript = False

        i = 0
        while i < len(lines):
            line = lines[i]
            stripped = line.strip()
            line_num = i + 1

            # Track iscript blocks
            if in_iscript:
                if stripped.startswith('[endscript]') or stripped.startswith('@endscript'):
                    in_iscript = False
                output_lines.append(line)
                i += 1
                continue
            if stripped.startswith('[iscript]') or stripped.startswith('@iscript'):
                in_iscript = True
                output_lines.append(line)
                i += 1
                continue

            # Skip empty, comment, label
            if not stripped or stripped.startswith(';') or stripped.startswith('*'):
                output_lines.append(line)
                i += 1
                continue

            # Character name line
            if stripped.startswith('#'):
                name_part = stripped[1:].split(':')[0].strip()
                if name_part:
                    # Check if this character name has a translation
                    # (character names are replaced via chara_new, not here)
                    pass
                output_lines.append(line)
                i += 1
                continue

            # Tag lines
            if stripped.startswith('[') or stripped.startswith('@'):
                new_line = self._apply_tag_translation(
                    line, line_num, rel_path, file_translations)
                if new_line != line:
                    modified = True
                output_lines.append(new_line)
                i += 1
                continue

            # Dialogue text - collect multi-line
            text_lines_indices = [i]
            j = i + 1
            while j < len(lines):
                next_line = lines[j].strip()
                if (not next_line or next_line.startswith(';') or
                    next_line.startswith('*') or next_line.startswith('#') or
                    next_line.startswith('[') or next_line.startswith('@')):
                    break
                text_lines_indices.append(j)
                j += 1

            location = f"Line{line_num}"
            entry = file_translations.get(location)
            if entry and entry['translated']:
                original_full = '\n'.join(lines[idx].strip() for idx in text_lines_indices)
                # Re-attach display tags
                translated = add_display_tags_back(
                    original_full,
                    entry['translated'],
                    self.dialog_wrap_width,
                    self.dialog_lines_per_page
                )
                leading = line[:len(line) - len(line.lstrip())]
                output_lines.extend(
                    leading + translated_line
                    for translated_line in translated.split('\n')
                )
                modified = True
                self.stats['applied'] += 1
            elif entry and not entry['translated']:
                output_lines.extend(lines[idx] for idx in text_lines_indices)
                self.stats['skipped'] += 1
            else:
                output_lines.extend(lines[idx] for idx in text_lines_indices)

            i = j
            continue

        if not modified:
            return None

        return (line_ending.join(output_lines), encoding)

    def _apply_tag_translation(self, line: str, line_num: int,
                               source_file: str,
                               file_translations: dict) -> str:
        """Apply translations to tag parameters on a line."""
        work_line = line
        if work_line.strip().startswith('@'):
            # Convert for analysis but keep original format
            pass

        tags = find_tags_in_line(work_line.strip() if not work_line.strip().startswith('@')
                                 else '[' + work_line.strip()[1:] + ']')

        for _, _, tag_content in tags:
            tag_name, params = parse_tag_params(tag_content)
            tag_lower = tag_name.lower()

            if tag_lower in TAG_TRANSLATION_TYPES:
                param_key, loc_suffix = TAG_TRANSLATION_TYPES[tag_lower]
                if param_key in params:
                    location = f"Line{line_num}/{loc_suffix}"
                    entry = file_translations.get(location)
                    if entry and entry['translated']:
                        line = replace_tag_param(
                            line, tag_name, param_key,
                            params[param_key], entry['translated']
                        )
                        self.stats['applied'] += 1
                    elif entry and not entry['translated']:
                        self.stats['skipped'] += 1

        return line


def load_translations(json_path: Path) -> dict:
    """
    Load translation JSON and organize by source_file and location.
    Returns: {source_file: {location: entry_dict}}
    """
    with open(json_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    translation_map = {}
    for entry in data['strings']:
        source_file = entry['source_file']
        location = entry['location']
        if source_file not in translation_map:
            translation_map[source_file] = {}
        translation_map[source_file][location] = entry

    return translation_map


def cmd_import(args):
    """Import translations into game files."""
    json_path = Path(args.input)
    game_dir = Path(args.game_dir)
    output_dir = Path(args.output)

    if not json_path.exists():
        print(f"Error: Translation file not found: {json_path}")
        return 1
    if not game_dir.exists():
        print(f"Error: Game directory not found: {game_dir}")
        return 1

    print(f"Loading translations: {json_path}")
    translation_map = load_translations(json_path)
    translated_count = sum(
        1 for entries in translation_map.values()
        for e in entries.values() if e.get('translated')
    )
    total_count = sum(len(entries) for entries in translation_map.values())
    print(f"Loaded {translated_count}/{total_count} translated entries")

    if translated_count == 0:
        print("Warning: No translated entries found. Nothing to import.")
        return 0

    # Copy game dir to output if different
    if output_dir != game_dir:
        print(f"Copying {game_dir} -> {output_dir}")
        if output_dir.exists():
            shutil.rmtree(output_dir)
        shutil.copytree(game_dir, output_dir)
    else:
        print("Warning: Modifying game directory in-place!")

    # Apply translations
    importer = KSImporter(
        translation_map,
        output_dir,
        dialog_wrap_width=args.dialog_wrap_width,
        dialog_lines_per_page=args.dialog_lines_per_page
    )
    modified_files = 0

    for ks_file in sorted(output_dir.rglob('*.ks')):
        result = importer.import_file(ks_file)
        if result is not None:
            content, encoding = result
            ks_file.write_bytes(content.encode(encoding))
            modified_files += 1

    print(f"\nImport complete:")
    print(f"  Modified files: {modified_files}")
    print(f"  Applied: {importer.stats['applied']}")
    print(f"  Skipped (untranslated): {importer.stats['skipped']}")
    return 0


def cmd_validate(args):
    """Validate a translation JSON file."""
    json_path = Path(args.input)
    game_dir = Path(args.game_dir) if args.game_dir else None

    if not json_path.exists():
        print(f"Error: File not found: {json_path}")
        return 1
    if game_dir and not game_dir.exists():
        print(f"Error: Game directory not found: {game_dir}")
        return 1

    print(f"Validating: {json_path}")
    with open(json_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    if 'info' not in data or 'strings' not in data:
        print("Error: Missing 'info' or 'strings' field")
        return 1

    total = len(data['strings'])
    translated = sum(1 for s in data['strings'] if s.get('translated'))
    untranslated = total - translated
    source_checked = None

    # Check for issues
    issues = []
    for entry in data['strings']:
        idx = entry.get('index', '?')
        if 'original' not in entry:
            issues.append(f"  [{idx}] Missing 'original' field")
        if 'translated' not in entry:
            issues.append(f"  [{idx}] Missing 'translated' field")
        if entry.get('translated') and 'original' in entry:
            # Check for potential issues in translation
            orig = entry['original']
            trans = entry['translated']
            # Check inline tag preservation
            orig_tags = extract_preserved_inline_tags(orig)
            if orig_tags:
                trans_tags = extract_preserved_inline_tags(trans)
                missing = orig_tags - trans_tags
                if missing:
                    missing_tags = ', '.join(
                        format_inline_tag(tag) for tag in sorted(missing)
                    )
                    issues.append(
                        f"  [{idx}] Missing inline tags in translation: {missing_tags}"
                    )

    if game_dir:
        source_checked, source_issues = validate_source_originals(
            data['strings'], game_dir)
        issues.extend(source_issues)

    print(f"\nValidation results:")
    print(f"  Total strings: {total}")
    print(f"  Translated: {translated} ({100*translated//total if total else 0}%)")
    print(f"  Untranslated: {untranslated}")
    if source_checked is not None:
        print(f"  Source checked: {source_checked}")
    if issues:
        print(f"\n  Issues ({len(issues)}):")
        for issue in issues[:20]:
            print(issue)
        if len(issues) > 20:
            print(f"  ... and {len(issues) - 20} more")
    else:
        print("  No issues found")

    if args.strict and issues:
        return 1
    return 0


def cmd_verify(args):
    """Verify import by comparing original and modified files."""
    original_dir = Path(args.original)
    modified_dir = Path(args.modified)

    if not original_dir.exists():
        print(f"Error: Original directory not found: {original_dir}")
        return 1
    if not modified_dir.exists():
        print(f"Error: Modified directory not found: {modified_dir}")
        return 1

    orig_files = set(f.relative_to(original_dir) for f in original_dir.rglob('*.ks'))
    mod_files = set(f.relative_to(modified_dir) for f in modified_dir.rglob('*.ks'))

    missing = orig_files - mod_files
    extra = mod_files - orig_files
    common = orig_files & mod_files

    changed = 0
    for rel in sorted(common):
        orig_content = (original_dir / rel).read_bytes()
        mod_content = (modified_dir / rel).read_bytes()
        if orig_content != mod_content:
            changed += 1

    print(f"Verification results:")
    print(f"  Total .ks files (original): {len(orig_files)}")
    print(f"  Total .ks files (modified): {len(mod_files)}")
    print(f"  Changed files: {changed}")
    if missing:
        print(f"  Missing in modified: {len(missing)}")
    if extra:
        print(f"  Extra in modified: {len(extra)}")
    return 0


def main():
    parser = argparse.ArgumentParser(
        description='Import translated text into TyranoScript .ks files')
    subparsers = parser.add_subparsers(dest='command', help='Sub-commands')

    # import subcommand
    p_import = subparsers.add_parser('import', help='Import translations')
    p_import.add_argument('input', type=str,
                          help='Translation JSON file (e.g., exported/script.json)')
    p_import.add_argument('game_dir', type=str,
                          help='Source game directory (e.g., Game)')
    p_import.add_argument('-o', '--output', type=str, default='Game_translated',
                          help='Output directory (default: Game_translated)')
    p_import.add_argument('--dialog-wrap-width', type=int,
                          default=DEFAULT_DIALOG_WRAP_WIDTH,
                          help='Approximate full-width characters per dialog line; 0 disables wrapping (default: 32)')
    p_import.add_argument('--dialog-lines-per-page', type=int,
                          default=DEFAULT_DIALOG_LINES_PER_PAGE,
                          help='Maximum wrapped lines before inserting an extra [p]; 0 disables extra page splitting (default: 2)')

    # validate subcommand
    p_validate = subparsers.add_parser('validate',
                                       help='Validate translation JSON')
    p_validate.add_argument('input', type=str,
                            help='Translation JSON file to validate')
    p_validate.add_argument('-g', '--game-dir', type=str, default=None,
                            help='Game directory for source/original checks')
    p_validate.add_argument('--strict', action='store_true',
                            help='Return exit code 1 if validation issues are found')

    # verify subcommand
    p_verify = subparsers.add_parser('verify',
                                     help='Verify import by comparing directories')
    p_verify.add_argument('original', type=str,
                          help='Original game directory')
    p_verify.add_argument('modified', type=str,
                          help='Modified game directory')

    args = parser.parse_args()

    if args.command == 'import':
        return cmd_import(args)
    elif args.command == 'validate':
        return cmd_validate(args)
    elif args.command == 'verify':
        return cmd_verify(args)
    else:
        parser.print_help()
        return 1


if __name__ == '__main__':
    exit(main())
