#!/usr/bin/env python3
"""
TyranoScript Text Exporter
Extracts translatable text from TyranoScript .ks files and outputs JSON.

Author: GalTransl-TyranoScript Project
"""

import json
import re
import argparse
from pathlib import Path
from dataclasses import dataclass, asdict
from typing import Optional


@dataclass
class TextEntry:
    index: int
    source_file: str
    location: str
    original: str
    translated: str
    context: str
    speaker: str
    code: int


# Regex patterns
TAG_PATTERN = re.compile(r'\[([^\]]+)\]')
PARAM_PATTERN = re.compile(r'(\w+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|(\S+))')
INLINE_TAG_PATTERN = re.compile(r'\[[^\]]+\]')
CJK_PATTERN = re.compile(r'[\u3000-\u9fff\uf900-\ufaff\ufe30-\ufe4f]')
EXPRESSION_PATTERN = re.compile(r'^&|^f\.|^sf\.|^tf\.')


def find_tags_in_line(line: str) -> list[str]:
    """
    Find all [...] tags in a line, properly handling quoted params with ] inside.
    Returns list of tag content strings (without brackets).
    """
    tags = []
    i = 0
    while i < len(line):
        if line[i] == '[':
            # Find matching ], respecting quotes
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
                    tags.append(line[i+1:j])
                    i = j
                    break
                j += 1
            else:
                # No matching ] found, treat rest as content
                break
        i += 1
    return tags


def parse_tag_params(tag_content: str) -> tuple[str, dict]:
    """Parse a tag like 'glink target="*label" text="hello"' into (name, params)."""
    parts = tag_content.strip().split(None, 1)
    tag_name = parts[0]
    params = {}
    if len(parts) > 1:
        for m in PARAM_PATTERN.finditer(parts[1]):
            key = m.group(1)
            value = m.group(2) if m.group(2) is not None else \
                    m.group(3) if m.group(3) is not None else m.group(4)
            params[key] = value
    return tag_name, params


def is_expression(text: str) -> bool:
    """Check if text is a TyranoScript expression (variable reference)."""
    cleaned = text.strip().strip('"').strip("'").strip()
    if not cleaned:
        return False
    return bool(EXPRESSION_PATTERN.match(cleaned))


def is_translatable_text(text: str) -> bool:
    """Check if text contains meaningful translatable content (CJK or substantial text)."""
    # Strip inline tags for analysis
    clean = INLINE_TAG_PATTERN.sub('', text).strip()
    if not clean:
        return False
    # Skip if it's just an expression
    if is_expression(clean):
        return False
    # Must contain CJK characters or be meaningful text
    if CJK_PATTERN.search(clean):
        return True
    # Allow Latin text that's long enough to be meaningful (not just tags/codes)
    if len(clean) >= 4 and any(c.isalpha() for c in clean):
        return True
    return False


def strip_inline_display_tags(text: str) -> str:
    """
    Remove display-control inline tags ([l], [p], [r], [cm]) from text
    but preserve meaningful inline tags ([ruby text="x"]).
    """
    # Tags that are purely display control and should be stripped for translation
    display_tags = {'l', 'p', 'r', 'cm', 'er', 'wait', 'hidemessage'}
    
    def replace_tag(m):
        tag_content = m.group(0)[1:-1]  # Remove [ and ]
        tag_name = tag_content.split()[0].split('/')[0]
        if tag_name.lower() in display_tags:
            return ''
        return m.group(0)
    
    result = INLINE_TAG_PATTERN.sub(replace_tag, text)
    return result.strip()


class KSParser:
    """Parser for TyranoScript .ks files."""

    def __init__(self):
        self.entries: list[TextEntry] = []
        self.index = 0
        self.in_iscript = False
        self.current_speaker = ''
        self.speaker_map: dict[str, str] = {}  # name_id -> jname

    def set_speaker_map(self, speaker_map: dict):
        self.speaker_map = speaker_map

    def resolve_speaker(self, speaker_id: str) -> str:
        """Resolve speaker ID to display name."""
        if speaker_id in self.speaker_map:
            return self.speaker_map[speaker_id]
        return speaker_id

    def add_entry(self, source_file: str, location: str, original: str,
                  context: str, speaker: str = '', code: int = 0):
        """Add a text entry if it's translatable."""
        if not is_translatable_text(original):
            return
        # Clean the text for export
        cleaned = strip_inline_display_tags(original)
        if not cleaned:
            return
        entry = TextEntry(
            index=self.index,
            source_file=source_file,
            location=location,
            original=cleaned,
            translated='',
            context=context,
            speaker=speaker,
            code=code
        )
        self.entries.append(entry)
        self.index += 1

    def parse_file(self, file_path: Path, base_dir: Path):
        """Parse a single .ks file."""
        rel_path = str(file_path.relative_to(base_dir)).replace('\\', '/')
        
        try:
            content = file_path.read_text(encoding='utf-8')
        except UnicodeDecodeError:
            try:
                content = file_path.read_text(encoding='shift_jis')
            except (UnicodeDecodeError, LookupError):
                print(f"  Warning: Cannot decode {rel_path}, skipping")
                return

        lines = content.split('\n')
        self.in_iscript = False
        self.current_speaker = ''
        
        i = 0
        while i < len(lines):
            line = lines[i]
            i = self._process_line(line, i, lines, rel_path)
            i += 1

    def _process_line(self, line: str, line_idx: int, lines: list[str],
                      source_file: str) -> int:
        """Process a single line. Returns the last line index consumed."""
        stripped = line.strip()
        line_num = line_idx + 1  # 1-based

        # Handle iscript blocks
        if self.in_iscript:
            if stripped.startswith('[endscript]') or stripped.startswith('@endscript'):
                self.in_iscript = False
            return line_idx

        if stripped.startswith('[iscript]') or stripped.startswith('@iscript'):
            self.in_iscript = True
            return line_idx

        # Empty lines
        if not stripped:
            return line_idx

        # Comments
        if stripped.startswith(';'):
            return line_idx

        # Labels
        if stripped.startswith('*'):
            return line_idx

        # Character name line
        if stripped.startswith('#'):
            name_part = stripped[1:].strip()
            # Handle #name:face format
            if ':' in name_part:
                name_part = name_part.split(':')[0].strip()
            if name_part:
                self.current_speaker = self.resolve_speaker(name_part)
                # Export the character name itself if it has a jname
                # (handled separately via chara_new scanning)
            else:
                # '#' alone means narrator
                self.current_speaker = ''
            return line_idx

        # Tag-only lines (starting with [ or @)
        if stripped.startswith('[') or stripped.startswith('@'):
            self._process_tag_line(stripped, line_num, source_file)
            return line_idx

        # Dialogue/narration text
        # Collect multi-line text (lines that don't start with special chars)
        text_lines = [stripped]
        j = line_idx + 1
        while j < len(lines):
            next_line = lines[j].strip()
            # Stop at empty line, comment, label, tag line, or name line
            if (not next_line or next_line.startswith(';') or
                next_line.startswith('*') or next_line.startswith('#') or
                next_line.startswith('[') or next_line.startswith('@')):
                break
            text_lines.append(next_line)
            j += 1

        full_text = '\n'.join(text_lines)
        location = f"Line{line_num}"
        self.add_entry(
            source_file=source_file,
            location=location,
            original=full_text,
            context='dialog',
            speaker=self.current_speaker,
            code=1
        )
        return j - 1  # Will be incremented by caller

    def _process_tag_line(self, line: str, line_num: int, source_file: str):
        """Extract translatable text from tag lines."""
        # Handle @ syntax: convert to bracket form
        if line.startswith('@'):
            line = '[' + line[1:] + ']'

        # Find all tags in the line (properly handles ] inside quotes)
        for tag_content in find_tags_in_line(line):
            tag_name, params = parse_tag_params(tag_content)
            tag_lower = tag_name.lower()

            # glink - graphical choice button
            if tag_lower == 'glink' and 'text' in params:
                text = params['text']
                if not is_expression(text):
                    self.add_entry(
                        source_file=source_file,
                        location=f"Line{line_num}/glink.text",
                        original=text,
                        context='choice',
                        speaker='',
                        code=2
                    )

            # title - game title
            elif tag_lower == 'title' and 'name' in params:
                self.add_entry(
                    source_file=source_file,
                    location=f"Line{line_num}/title.name",
                    original=params['name'],
                    context='game_title',
                    speaker='',
                    code=0
                )

            # chara_new with jname - character display name
            elif tag_lower == 'chara_new' and 'jname' in params:
                jname = params['jname']
                name_id = params.get('name', '')
                if not is_expression(jname):
                    self.add_entry(
                        source_file=source_file,
                        location=f"Line{line_num}/chara_new.jname",
                        original=jname,
                        context='chara_name',
                        speaker=name_id,
                        code=3
                    )

            # jname_config - character name configuration
            elif tag_lower == 'jname_config' and 'jname' in params:
                jname = params['jname']
                name_id = params.get('name', '')
                if not is_expression(jname):
                    self.add_entry(
                        source_file=source_file,
                        location=f"Line{line_num}/jname_config.jname",
                        original=jname,
                        context='chara_name',
                        speaker=name_id,
                        code=3
                    )

            # button with hint
            elif tag_lower == 'button' and 'hint' in params:
                hint = params['hint']
                if not is_expression(hint):
                    self.add_entry(
                        source_file=source_file,
                        location=f"Line{line_num}/button.hint",
                        original=hint,
                        context='ui_text',
                        speaker='',
                        code=4
                    )

            # ptext/mtext with text parameter
            elif tag_lower in ('ptext', 'mtext') and 'text' in params:
                text = params['text']
                if not is_expression(text):
                    self.add_entry(
                        source_file=source_file,
                        location=f"Line{line_num}/{tag_lower}.text",
                        original=text,
                        context='display_text',
                        speaker='',
                        code=5
                    )

            # dialog tag with text
            elif tag_lower == 'dialog' and 'text' in params:
                text = params['text']
                if not is_expression(text):
                    self.add_entry(
                        source_file=source_file,
                        location=f"Line{line_num}/dialog.text",
                        original=text,
                        context='dialog',
                        speaker='',
                        code=1
                    )

            # savesnap with title
            elif tag_lower == 'savesnap' and 'title' in params:
                title = params['title']
                if not is_expression(title):
                    self.add_entry(
                        source_file=source_file,
                        location=f"Line{line_num}/savesnap.title",
                        original=title,
                        context='save_title',
                        speaker='',
                        code=6
                    )

            # pushlog with text
            elif tag_lower == 'pushlog' and 'text' in params:
                text = params['text']
                if not is_expression(text):
                    self.add_entry(
                        source_file=source_file,
                        location=f"Line{line_num}/pushlog.text",
                        original=text,
                        context='dialog',
                        speaker='',
                        code=1
                    )


def scan_speaker_map(game_dir: Path) -> dict[str, str]:
    """Pre-scan all .ks files to build a speaker name map."""
    speaker_map = {}
    for ks_file in game_dir.rglob('*.ks'):
        try:
            content = ks_file.read_text(encoding='utf-8')
        except UnicodeDecodeError:
            try:
                content = ks_file.read_text(encoding='shift_jis')
            except (UnicodeDecodeError, LookupError):
                continue

        for line in content.split('\n'):
            stripped = line.strip()
            if not stripped.startswith('[') and not stripped.startswith('@'):
                continue
            if stripped.startswith('@'):
                stripped = '[' + stripped[1:] + ']'
            for tag_content in find_tags_in_line(stripped):
                tag_name, params = parse_tag_params(tag_content)
                if tag_name.lower() == 'chara_new' and 'jname' in params:
                    name_id = params.get('name', '')
                    jname = params['jname']
                    if name_id and not is_expression(jname):
                        speaker_map[name_id] = jname
                elif tag_name.lower() == 'jname_config' and 'jname' in params:
                    name_id = params.get('name', '')
                    jname = params['jname']
                    if name_id and not is_expression(jname):
                        speaker_map[name_id] = jname

    return speaker_map


def export_scripts(game_dir: Path, output_dir: Path, split: bool = False):
    """
    Export translatable text from all .ks files.

    Args:
        game_dir: Root game directory (e.g., 'Game/')
        output_dir: Output directory for JSON files
        split: If True, create per-file JSON outputs
    """
    print(f"Scanning: {game_dir}")

    # Build speaker map first
    speaker_map = scan_speaker_map(game_dir)
    print(f"Found {len(speaker_map)} character name mappings")

    # Find all .ks files
    scenario_dir = game_dir / 'data' / 'scenario'
    plugin_dir = game_dir / 'data' / 'others' / 'plugin'

    ks_files = []
    if scenario_dir.exists():
        ks_files.extend(sorted(scenario_dir.rglob('*.ks')))
    if plugin_dir.exists():
        ks_files.extend(sorted(plugin_dir.rglob('*.ks')))

    if not ks_files:
        print("Error: No .ks files found")
        return

    print(f"Processing {len(ks_files)} .ks files...")

    # Parse all files
    parser = KSParser()
    parser.set_speaker_map(speaker_map)

    per_file_entries: dict[str, list[TextEntry]] = {}

    for ks_file in ks_files:
        start_idx = parser.index
        parser.parse_file(ks_file, game_dir)
        end_idx = parser.index

        if end_idx > start_idx:
            rel_path = str(ks_file.relative_to(game_dir)).replace('\\', '/')
            per_file_entries[rel_path] = parser.entries[start_idx:end_idx]

    # Build output
    all_entries = parser.entries
    print(f"Extracted {len(all_entries)} translatable strings")

    # Find game title
    game_title = ''
    for entry in all_entries:
        if entry.context == 'game_title':
            game_title = entry.original
            break

    output_dir.mkdir(parents=True, exist_ok=True)

    # Write main script.json
    output_data = {
        'info': {
            'game_title': game_title,
            'version': '1.0',
            'string_count': len(all_entries)
        },
        'strings': [asdict(e) for e in all_entries]
    }

    script_path = output_dir / 'script.json'
    with open(script_path, 'w', encoding='utf-8') as f:
        json.dump(output_data, f, ensure_ascii=False, indent=2)
    print(f"Written: {script_path}")

    # Write untranslated.json (dialog only)
    dialog_entries = [e for e in all_entries if e.context == 'dialog']
    untranslated_dialog = {
        'info': {
            'game_title': game_title,
            'version': '1.0',
            'string_count': len(dialog_entries)
        },
        'strings': [asdict(e) for e in dialog_entries]
    }
    dialog_path = output_dir / 'untranslated_dialog.json'
    with open(dialog_path, 'w', encoding='utf-8') as f:
        json.dump(untranslated_dialog, f, ensure_ascii=False, indent=2)
    print(f"Written: {dialog_path}")

    # Write untranslated_all.json (all entries for translation)
    untranslated_all = {
        'info': {
            'game_title': game_title,
            'version': '1.0',
            'string_count': len(all_entries)
        },
        'strings': [asdict(e) for e in all_entries]
    }
    all_path = output_dir / 'untranslated_all.json'
    with open(all_path, 'w', encoding='utf-8') as f:
        json.dump(untranslated_all, f, ensure_ascii=False, indent=2)
    print(f"Written: {all_path}")

    # Write per-file split if requested
    if split:
        split_dir = output_dir / 'split'
        split_dir.mkdir(parents=True, exist_ok=True)
        for rel_path, entries in per_file_entries.items():
            safe_name = rel_path.replace('/', '_').replace('\\', '_')
            safe_name = safe_name.rsplit('.', 1)[0] + '.json'
            split_data = {
                'info': {
                    'source_file': rel_path,
                    'string_count': len(entries)
                },
                'strings': [asdict(e) for e in entries]
            }
            split_path = split_dir / safe_name
            with open(split_path, 'w', encoding='utf-8') as f:
                json.dump(split_data, f, ensure_ascii=False, indent=2)
        print(f"Written {len(per_file_entries)} split files to: {split_dir}")

    # Write format specification
    write_format_spec(output_dir)
    print(f"Written: {output_dir / 'format_specification.json'}")


def write_format_spec(output_dir: Path):
    """Write the format specification JSON for AI translators."""
    spec = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "GalTransl-TyranoScript Translation File Format",
        "description": "TyranoScript 遊戲翻譯檔案格式說明，供 AI 翻譯代理參考",
        "version": "1.0",
        "file_structure": {
            "info": {
                "description": "翻譯檔案的元數據資訊",
                "fields": {
                    "game_title": {"type": "string", "description": "遊戲原始標題"},
                    "version": {"type": "string", "description": "翻譯檔案版本"},
                    "string_count": {"type": "integer", "description": "總字串數量"}
                }
            },
            "strings": {
                "description": "可翻譯字串陣列，每個元素代表一個需要翻譯的文本條目",
                "type": "array"
            }
        },
        "strings_array_fields": {
            "index": {
                "type": "integer",
                "description": "字串在陣列中的唯一索引編號，從 0 開始遞增",
                "translation_note": "此欄位僅供定位用途，翻譯時不需修改"
            },
            "source_file": {
                "type": "string",
                "description": "此文本來源的 .ks 腳本檔案相對路徑",
                "translation_note": "此欄位用於導入與 validate --game-dir 原文一致性檢查，翻譯時不需修改"
            },
            "location": {
                "type": "string",
                "description": "文本在來源檔案中的精確位置",
                "format_examples": {
                    "dialog": "Line42 - 第42行的對話文本",
                    "glink_choice": "Line15/glink.text - 第15行的選項文本",
                    "chara_name": "Line8/chara_new.jname - 第8行的角色名定義",
                    "title": "Line3/title.name - 第3行的遊戲標題"
                },
                "translation_note": "此欄位用於導入與 validate --game-dir 原文一致性檢查，翻譯時不需修改"
            },
            "original": {
                "type": "string",
                "description": "原始日文文本",
                "translation_note": "請勿修改此欄位；validate --game-dir 會用它比對來源 .ks 內容是否仍一致"
            },
            "translated": {
                "type": "string",
                "description": "翻譯後的文本，空字串表示尚未翻譯",
                "translation_note": "請將翻譯填入此欄位"
            },
            "context": {
                "type": "string",
                "description": "文本的語境分類",
                "possible_values": {
                    "dialog": "對話或旁白文本",
                    "choice": "選項文本（glink 或 link 按鈕）",
                    "chara_name": "角色顯示名稱",
                    "game_title": "遊戲標題",
                    "ui_text": "UI 介面文字（按鈕提示等）",
                    "display_text": "畫面顯示文字（ptext/mtext）",
                    "save_title": "存檔標題文字"
                },
                "translation_note": "此欄位僅供參考，翻譯時不需修改"
            },
            "speaker": {
                "type": "string",
                "description": "說話者名稱（對話文本適用），空字串表示旁白",
                "translation_note": "此欄位僅供參考，有助於理解語境"
            },
            "code": {
                "type": "integer",
                "description": "文本類型代碼",
                "possible_values": {
                    "0": "系統/標題文字",
                    "1": "對話/旁白",
                    "2": "選項",
                    "3": "角色名稱",
                    "4": "UI 文字",
                    "5": "顯示文字",
                    "6": "存檔標題"
                },
                "translation_note": "此欄位僅供定位用途，翻譯時不需修改"
            }
        },
        "translation_guidelines": {
            "inline_tags": "文本中可能包含 [ruby text=\"xx\"] 等內嵌標記，翻譯時請保留標記結構",
            "newlines": "\\n 表示換行，翻譯後可調整換行位置但建議保持類似長度",
            "source_validation": "導入前建議執行 python import_script.py validate exported/script.json --game-dir Game；若原始 .ks 在導出後被增刪行或修改原文，會報告 location/original 不一致",
            "speaker_context": "speaker 欄位提供說話者資訊，有助於判斷語氣和用詞",
            "name_consistency": "角色名稱（chara_name）翻譯後需在所有出現處保持一致"
        }
    }
    spec_path = output_dir / 'format_specification.json'
    with open(spec_path, 'w', encoding='utf-8') as f:
        json.dump(spec, f, ensure_ascii=False, indent=2)


def main():
    parser = argparse.ArgumentParser(
        description='Export translatable text from TyranoScript .ks files')
    parser.add_argument('game_dir', type=Path,
                        help='Game directory (extracted from .asar)')
    parser.add_argument('-o', '--output', type=Path, default=Path('exported'),
                        help='Output directory (default: exported)')
    parser.add_argument('-s', '--split', action='store_true',
                        help='Also output per-file split JSON')

    args = parser.parse_args()

    if not args.game_dir.exists():
        print(f"Error: Directory not found: {args.game_dir}")
        return 1

    export_scripts(args.game_dir, args.output, args.split)
    return 0


if __name__ == '__main__':
    exit(main())
