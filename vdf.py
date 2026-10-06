"""Valve's KeyValues format, which is what every Steam metadata source speaks.

Three different tools answer "what depots does this app have" and all three
answer it in this format:

- `steamcmd +app_info_print <appid>` prints it to stdout, as text.
- A Steam install's `appcache/appinfo.vdf` and `config/config.vdf` are stored in
  it in the *binary* encoding (see below).
- `librarycache/<appid>.vdf` and the `appmanifest_*.acf` files are text and are
  close enough to be read by the same parser.

So this is written once, here, and everything else in the tool reads its output
rather than doing its own tokenising. A per-module regex pile is how a format
like this goes wrong: the depots block nests four deep and its keys are quoted
numbers, so any pattern that looks for `"manifests"` then assumes the next
quoteds thing is the value walks straight past the branch name and reads a
manifest id as a depot id.

**Both encodings are parsed here.** The binary dialect is a type byte, then a
null-terminated name and either a typed value or a nested block, with native
little-endian ints where the text form has decimal strings. `loads` reads text
and `loads_binary` reads binary, and both hand back the same shape -- every
value is a `str` either way -- so `get`, `as_int` and `as_dict` work on the
result without the caller asking which dialect produced it.

`config.vdf` is read as binary because that is how the Steam *client* writes it,
and it holds the depot decryption keys for titles an account owns, which is the
only local record of them; `depotkeys.py` is the caller. `appinfo.vdf` is
deliberately still not read -- `appinfo.py` says why, and that reason is about
that particular file rather than about this format.

The one thing this is strict about is refusing to silently return half a tree.
A truncated `app_info_print` -- which is what a killed steamcmd leaves behind --
has to be an error, because the alternative is a depot list that is short by
whatever the pipe swallowed, and a download that is confidently missing content.
The binary reader keeps to the same line: an unknown type byte is refused rather
than read as the end, because its length is not knowable, so there is no way to
step over one and return the rest as if it were a tree.
"""

from __future__ import annotations

import struct
from typing import Any


class VdfError(ValueError):
    """The text was not KeyValues, or ended in the middle of a tree."""


# A KeyValues token is a quoted string, a brace, or a bare run. Bare runs are
# legal and Valve uses them in the two places we care about: `AppID 1145360
# "Dota 2" {` at the head of an app_info_print block, and booleans.
_WHITESPACE = " \t\r\n"


class _Reader:
    """A cursor over the text, with the tokenising done.

    Kept as a class rather than a generator over an index because the parser
    recurses and every level needs to know where it stopped -- `key` may be
    followed by a value or by `{`, and the difference is a lookahead.
    """

    # A leading byte-order mark is stripped rather than treated as content. Every
    # editor on Windows writes one by default, so a hand-saved appmanifest starts
    # with U+FEFF, and that is not whitespace to this tokenizer -- it becomes the
    # first character of the first key, which parses as the key `\ufeff"AppState"`
    # instead of `AppState`. The result is not an error: the file parses fine and
    # silently yields an empty document, and every field in it reads as zero.
    BOM = "\ufeff"

    def __init__(self, text: str) -> None:
        self.text = text.lstrip(self.BOM)
        self.at = 0

    def eof(self) -> bool:
        return self.at >= len(self.text)

    def skip(self) -> None:
        """Move past whitespace and comments."""
        while self.at < len(self.text):
            char = self.text[self.at]
            if char in _WHITESPACE:
                self.at += 1
                continue
            # `//` to end of line. Valve's own parser accepts it and it appears
            # in hand-edited configs often enough that a bare `//` key would
            # otherwise swallow the rest of the file.
            if self.text.startswith("//", self.at):
                end = self.text.find("\n", self.at)
                self.at = len(self.text) if end < 0 else end + 1
                continue
            break

    def peek(self) -> str:
        self.skip()
        return "" if self.eof() else self.text[self.at]

    def token(self) -> str:
        """One quoted string, or a bare run of non-space characters."""
        self.skip()
        if self.eof():
            raise VdfError("unexpected end of text")
        char = self.text[self.at]
        if char == '"':
            self.at += 1
            out: list[str] = []
            while True:
                if self.eof():
                    raise VdfError("a quoted key or value never closed")
                here = self.text[self.at]
                if here == "\\" and self.at + 1 < len(self.text):
                    # Valve escapes only these four. Keeping every backslash
                    # literally would turn a Windows path in a launch option
                    # into something with stray slashes in it.
                    nxt = self.text[self.at + 1]
                    out.append({"n": "\n", "t": "\t", '"': '"', "\\": "\\"}.get(nxt, nxt))
                    self.at += 2
                    continue
                if here == '"':
                    self.at += 1
                    return "".join(out)
                out.append(here)
                self.at += 1
        end = self.at
        while end < len(self.text) and self.text[end] not in _WHITESPACE + "{}":
            end += 1
        if end == self.at:
            raise VdfError(f"unexpected {char!r} at offset {self.at}")
        out_s = self.text[self.at:end]
        self.at = end
        return out_s

    def at_brace(self) -> bool:
        return self.peek() == "{"


def _parse_body(reader: _Reader, top: bool) -> dict[str, Any]:
    """Everything up to the closing brace (or, at the top, to the end).

    Duplicate keys collapse -- last one wins -- because that is what every
    consumer of this format does, and because the depot block legitimately
    repeats a key in one file: a branch called `beta` appears under both
    `manifests` and `branches` in some dumps.
    """
    out: dict[str, Any] = {}
    while True:
        # Skip first, then test for the end. Testing the raw index instead would
        # leave trailing whitespace looking like more content, and the loop would
        # go on to demand a key from a document that had already finished -- which
        # is what every VDF file ends with.
        reader.skip()
        if reader.eof():
            if top:
                return out
            raise VdfError("a block opened with { never closed")
        if reader.peek() == "}":
            reader.at += 1
            # A stray close at the top level is tolerated rather than fatal: some
            # tools print a trailing `}` with no opening, and refusing the whole
            # document over it loses a good parse.
            return out
        key = reader.token()
        if reader.at_brace():
            reader.at += 1
            out[key] = _parse_body(reader, top=False)
        else:
            out[key] = reader.token()


def loads(text: str) -> dict[str, Any]:
    """Parse a KeyValues document into nested dicts of str.

    A document may hold several sibling trees (`AppID 1 {...}` then `AppID 2
    {...}`) rather than one outer object, which is the shape of
    `app_info_print` output. Those come back as `{"AppID 1": {...}}` unless a
    caller asks otherwise -- see `loads_blocks`.
    """
    return _parse_body(_Reader(text), top=True)


def loads_blocks(text: str) -> dict[str, dict[str, Any]]:
    """Parse a multi-tree document into `{"header": {...}, ...}`.

    `loads` throws the header away: it reads `AppID 570 "dota 2"` as the key
    `AppID` and then discards the rest as unrelated values, so a caller asking
    "which app was this block for?" gets nothing. This keeps the header.

    The header is everything between the end of the previous block and the
    opening brace, and it has to be gathered as *tokens* rather than as one
    string. An app_info_print header is `AppID 570 "Dota 2"` -- three tokens,
    the middle unquoted, the last quoted because it contains a space. Taking it
    as one whitespace-delimited string and then splitting it on a space to find
    the name is how `"Dota 2"` becomes `2`, and the block gets filed under a key
    that means nothing.
    """
    reader = _Reader(text)
    blocks: dict[str, dict[str, Any]] = {}
    while True:
        reader.skip()
        if reader.eof():
            return blocks
        parts: list[str] = []
        while True:
            parts.append(reader.token())
            if reader.at_brace():
                break
        reader.at += 1                      # the `{`
        name = " ".join(parts)
        if name in blocks:
            # Two blocks under one header (an app with two names, which Valve
            # does for a renamed title). Keep the first rather than silently
            # replacing a good block with a thinner one.
            _parse_body(reader, top=False)
            continue
        blocks[name] = _parse_body(reader, top=False)


def get(tree: Any, *path: str, default: Any = None) -> Any:
    """Walk a path of keys, returning `default` rather than raising.

    Every caller here is asking a question whose answer may legitimately be
    absent -- a game with no `config/installdir`, an app whose depots carry no
    `maxsize` -- so a miss is a normal result and not an error.
    """
    node = tree
    for key in path:
        if not isinstance(node, dict):
            return default
        if key not in node:
            return default
        node = node[key]
    return node


def as_int(value: Any, default: int = 0) -> int:
    """A KeyValues value that might be a number, a string number, or junk.

    Depots are keyed by quoted numbers and their values come back as strings,
    while `maxsize` inside a manifest block comes back as a real int. Both have
    to work at the call site.
    """
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    text = str(value or "").strip()
    if text.lstrip("-").isdigit():
        return int(text)
    return default


def as_dict(tree: Any) -> dict[str, Any]:
    """A sub-tree, or an empty dict. For when the block may be absent."""
    return tree if isinstance(tree, dict) else {}


def loads_binary(data: bytes) -> dict[str, Any]:
    """Parse the binary KeyValues dialect into the same shape `loads` returns.

    The same format family as the text above, in the encoding Steam's own client
    writes `config/config.vdf` and `appcache/appinfo.vdf` in: a type byte, then
    either a null-terminated name and a typed value or a nested block. Values
    arrive as native little-endian ints rather than decimal text, which is the
    only difference a caller sees -- everything is handed back as `str`, exactly
    as the text parser does, so `as_int` and `get` work on either.

    **Both dialects are here because two callers now need them, and one parser
    per format is the point of this module.** `config.vdf` is how Steam records
    the depot decryption keys for titles the account owns, and it is binary --
    written by the Steam client, not by steamcmd, which is what makes it the only
    local record of them. An earlier version of this module refused the binary
    dialect on the grounds that supporting it meant a second parser; that reason
    stopped being true the moment something needed the keys, and the refusal was
    costing a real capability rather than preventing a hypothetical second way to
    be wrong.

    `appinfo.py` still does not read `appinfo.vdf`, and that is now a decision
    about that file rather than about this format -- see its docstring.

    Unknown type bytes are refused rather than skipped. A length is not knowable
    for an unrecognised type, so there is no way to step over one, and treating
    it as the end would return a half-read tree that looks like a real answer.

    **This walks bytes, not text.** The obvious implementation decodes the whole
    file to `str` and works on that, and it is wrong: a real `config.vdf`
    contains raw 4-byte little-endian ints, which are not valid UTF-8, so the
    decode raises on the first `LastUpdated` and the file is unreadable. Names
    and string values are decoded where they are read, and everything else stays
    as bytes until its width is known.
    """
    if not data:
        raise VdfError("no binary KeyValues data")
    if b"\x00" not in data[:4096]:
        # The text dialect has no null bytes at all, so a file without one is a
        # text document that reached the wrong function. Saying so beats walking
        # it as binary and inventing a tree out of punctuation.
        raise VdfError(
            "this has no null bytes in it, so it is the text KeyValues dialect "
            "rather than the binary one; use loads() for it"
        )
    return _parse_binary(data, 0, top=True)[0]


# Type bytes, from SteamKit2's `KeyValue.Type` -- the same enumeration Valve's
# own reader uses, so a file this accepts is a file Steam accepts.
_BIN_NONE, _BIN_STRING, _BIN_INT32, _BIN_FLOAT32 = 0, 1, 2, 3
_BIN_POINTER, _BIN_WIDESTRING, _BIN_COLOR, _BIN_UINT64 = 4, 5, 6, 7
_BIN_END, _BIN_INT64, _BIN_ALTERNATE_END = 8, 10, 11


def _bin_string(data: bytes, at: int) -> tuple[str, int]:
    """One null-terminated name or value, decoded."""
    end = data.find(b"\x00", at)
    if end < 0:
        raise VdfError("a binary KeyValues string never closed")
    # Names and string values are text by definition. A lone bad byte in one is
    # replaced rather than fatal: the surrounding structure is still walkable and
    # a mangled character in a display name is not worth losing the tree over.
    return data[at:end].decode("utf-8", errors="replace"), end + 1


def _parse_binary(data: bytes, at: int, top: bool) -> tuple[dict[str, Any], int]:
    """One block, and the offset just past it.

    **The offset is returned as well as the tree, and that is load-bearing.** A
    nested block is variable length and the only way past one is to recurse, so
    the reader has to come back knowing how much it read. Returning only the
    tree leaves the caller looking at the same position it started from, which
    does not loop forever -- the recursion consumes its own END byte and returns
    -- it silently re-reads the block it just parsed as a sibling of itself,
    producing a tree where each level also appears flattened at every level
    above it. `config.vdf` then reads as having one depot where it has thousands,
    and every one but the first is unreachable.
    """
    out: dict[str, Any] = {}
    while True:
        if at >= len(data):
            if top:
                return out, at
            raise VdfError("a binary KeyValues block opened with 0x00 never closed")
        kind = data[at]
        at += 1
        if kind in (_BIN_END, _BIN_ALTERNATE_END):
            return out, at
        name, at = _bin_string(data, at)

        if kind == _BIN_NONE:
            out[name], at = _parse_binary(data, at, top=False)
            continue
        if kind == _BIN_STRING:
            value, at = _bin_string(data, at)
            out[name] = value
            continue
        if kind == _BIN_WIDESTRING:
            raise VdfError(
                "binary KeyValues type 5 (WideString) is not supported; nothing "
                "in Steam's own files uses it"
            )
        # Fixed-width numeric types. Little-endian, because every platform Steam
        # runs on is one and the format has no endianness marker.
        if kind in (_BIN_INT32, _BIN_FLOAT32, _BIN_COLOR, _BIN_POINTER):
            width, pack = 4, (None if kind == _BIN_FLOAT32 else "i")
        elif kind in (_BIN_UINT64, _BIN_INT64):
            width, pack = 8, ("Q" if kind == _BIN_UINT64 else "q")
        else:
            raise VdfError(
                f"binary KeyValues type {kind} is not one this parser knows, and "
                f"its length cannot be known, so the file cannot be walked past "
                f"it; refusing rather than returning half a tree"
            )
        chunk = data[at:at + width]
        if len(chunk) < width:
            raise VdfError("a binary KeyValues number ran off the end of the file")
        at += width
        if kind == _BIN_FLOAT32:
            out[name] = repr(struct.unpack("<f", chunk)[0])
        else:
            out[name] = str(struct.unpack(f"<{pack}", chunk)[0])
