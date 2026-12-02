"""Finding an encrypted archive's password in the text of its post.

A creator who encrypts a pack usually writes its password in the post that
carries it: "Password: …", "パスワード：…", "pw is 「…」". The words after such
a label are the candidates, and each is tried on the archive until one opens
it. The pictures inside are stored decrypted, so the password is used once,
to extract them, and is not kept.
"""

import html
import re
from pathlib import Path

from .archive_extractor import opens_with

# Labels a password is written after, in the languages the library's
# creators post in. A label inside a longer word (パス in パスタ) only adds a
# candidate that won't open anything.
_LABEL = re.compile(
    r"\bpass(?:word|wd|code|phrase)?\b|\bpwd?\b"
    r"|パスワード|パス|暗証番号|解凍キー|密码|密碼|解压码|비밀번호",
    re.IGNORECASE,
)
# Between a label and its password: "Password: x", "パス＝x", "pw → x",
# "password is x", "パスワードは x".
_BETWEEN = re.compile(r"^(?:\s|[:：=＝\-–—→>»|]|は|\bis\b)*", re.IGNORECASE)
_QUOTED = re.compile(r"「([^」]+)」|『([^』]+)』|【([^】]+)】|\"([^\"]+)\"|“([^”]+)”|`([^`]+)`")
_TRAILING = ".,;!?。、！？）)」』】\"'”"
# How many candidates one archive is tried with. Each wrong one costs a key
# derivation and, at most, its smallest file.
MAX_CANDIDATES = 24


def _plain(text: str) -> str:
    """A post body as plain lines: tags out, entities decoded, a paragraph
    or <br> ending its line."""
    text = re.sub(r"<br\s*/?>|</p>|</div>|</li>", "\n", text, flags=re.IGNORECASE)
    return html.unescape(re.sub(r"<[^>]+>", " ", text))


def password_candidates(*texts: str | None) -> list[str]:
    """What may be a password in `texts`, most likely first: for each label,
    a quoted word after it, the first word after it (with and without
    trailing punctuation), and the rest of its line."""
    found: list[str] = []

    def add(word: str) -> None:
        word = word.strip()
        if 2 <= len(word) <= 128 and word not in found:
            found.append(word)

    for text in texts:
        if not text:
            continue
        plain = _plain(text)
        for label in _LABEL.finditer(plain):
            line = plain[label.end():label.end() + 160].split("\n")[0]
            rest = line[_BETWEEN.match(line).end():]
            if quoted := _QUOTED.search(rest[:80]):
                add(next(g for g in quoted.groups() if g))
            words = rest.split()
            if words:
                add(words[0].strip(_TRAILING))
                add(words[0])
            add(rest.rstrip(_TRAILING + " "))
    return found[:MAX_CANDIDATES]


def find_password(path: Path, texts, given=()) -> str | None:
    """The first password that opens the archive at `path`, or None when none
    does. `given` are passwords a downloader recorded for the post, tried
    first and as written; then the candidates read from `texts`."""
    candidates = dict.fromkeys([*given, *password_candidates(*texts)])
    for candidate in candidates:
        if opens_with(path, candidate):
            return candidate
    return None
