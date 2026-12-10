"""Source-code aware analysis.

Two things happen here, both transparent:

* **Layout reconstruction** uses word geometry (x offset divided by the median
  glyph width) to restore leading indentation that OCR drops.
* **Conservative normalisation** maps Unicode punctuation to ASCII and records
  every change. The untouched OCR text always remains available.

No character is inserted silently: indentation is flagged as geometric,
normalisations are listed in the report, and low-confidence tokens are exposed
for optional (never automatic) contextual suggestions.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from statistics import median

from .config import CodeSettings
from .fusion import FusedPage
from .logging_setup import get_logger

logger = get_logger("code")


@dataclass(frozen=True)
class LanguageSpec:
    name: str
    extensions: tuple[str, ...]
    keywords: tuple[str, ...]
    patterns: tuple[tuple[str, float, str], ...]
    case_insensitive: bool = False
    suggest_keywords: tuple[str, ...] = ()


_LANGUAGE_SPECS: tuple[LanguageSpec, ...] = (
    LanguageSpec(
        "python",
        (".py", ".pyw"),
        (
            "def", "class", "import", "from", "return", "if", "elif", "else", "for",
            "while", "try", "except", "finally", "with", "as", "pass", "raise",
            "yield", "lambda", "None", "True", "False", "and", "or", "not", "in",
            "is", "async", "await", "global", "nonlocal", "assert", "del", "break",
            "continue",
        ),
        (
            (r"(?m)^\s*(def|class)\s+\w+", 3.0, "def/class definition"),
            (r"(?m)^\s*(from\s+\S+\s+import|import\s+\S+)", 2.4, "import statement"),
            (r"\bself\.", 1.5, "self attribute"),
            (r"f[\"']", 1.0, "f-string"),
            (r"\bprint\s*\(", 1.0, "print call"),
            (r"__name__\s*==", 4.0, "main guard"),
        ),
        suggest_keywords=(
            "print", "len", "range", "str", "int", "float", "list", "dict", "set",
            "tuple", "open", "self", "super", "enumerate", "zip", "isinstance",
            "input", "map", "filter", "sorted", "sum", "min", "max", "any", "all",
            "append", "format", "join", "split", "strip", "replace", "items", "keys",
            "values", "get", "exception", "value",
        ),
    ),
    LanguageSpec(
        "javascript",
        (".js", ".jsx", ".mjs", ".cjs"),
        (
            "const", "let", "var", "function", "return", "if", "else", "for", "while",
            "do", "switch", "case", "break", "continue", "class", "extends", "new",
            "this", "typeof", "instanceof", "async", "await", "import", "export",
            "default", "try", "catch", "finally", "throw", "true", "false", "null",
            "undefined",
        ),
        (
            (r"\b(const|let)\s+\w+\s*=", 2.5, "const/let binding"),
            (r"=>", 2.0, "arrow function"),
            (r"\bconsole\.log\s*\(", 3.0, "console.log"),
            (r"\bfunction\s+\w*\s*\(", 2.0, "function declaration"),
            (r"===|!==", 1.0, "strict comparison"),
            (r"require\s*\(|module\.exports", 2.0, "CommonJS module"),
        ),
        suggest_keywords=(
            "console", "document", "window", "require", "module", "exports", "Promise",
            "Array", "Object", "String", "Number", "Boolean", "JSON", "Math", "parseInt",
            "parseFloat", "length", "push", "map", "filter", "reduce", "forEach", "fetch",
            "then", "catch", "async", "await", "querySelector", "addEventListener",
        ),
    ),
    LanguageSpec(
        "typescript",
        (".ts", ".tsx", ".mts", ".cts"),
        (
            "interface", "type", "enum", "implements", "namespace", "readonly",
            "public", "private", "protected", "declare", "abstract", "as", "satisfies",
            "const", "let", "function", "return", "import", "export", "async", "await",
        ),
        (
            (r":\s*(string|number|boolean|void|unknown|any)\b", 1.5, "type annotation"),
            (r"\binterface\s+\w+", 2.5, "interface declaration"),
            (r"\b(type|enum)\s+\w+", 2.0, "type/enum declaration"),
            (r"\bimport\s+type\b", 2.0, "type-only import"),
        ),
        suggest_keywords=("string", "number", "boolean", "unknown", "never", "Record", "Partial"),
    ),
    LanguageSpec(
        "java",
        (".java",),
        (
            "public", "private", "protected", "class", "interface", "extends",
            "implements", "static", "final", "void", "int", "String", "new", "return",
            "if", "else", "for", "while", "try", "catch", "finally", "throw", "import",
            "package", "boolean", "double", "float", "long", "char", "this", "super",
            "null", "true", "false", "synchronized",
        ),
        (
            (r"\bpublic\s+(static\s+)?(void|class|int|String)", 3.0, "public declaration"),
            (r"System\.out\.", 3.0, "System.out"),
            (r"import\s+java\.", 3.0, "java import"),
            (r"@Override", 2.5, "annotation"),
        ),
        suggest_keywords=("System", "String", "Integer", "ArrayList", "HashMap", "Override", "Exception"),
    ),
    LanguageSpec(
        "c",
        (".c", ".h"),
        (
            "include", "define", "int", "char", "float", "double", "void", "return",
            "if", "else", "for", "while", "switch", "case", "break", "continue",
            "struct", "typedef", "const", "static", "sizeof", "printf", "scanf",
            "malloc", "free", "NULL", "unsigned", "signed", "long", "short",
        ),
        (
            (r"#include\s*<", 4.0, "#include directive"),
            (r"\bint\s+main\s*\(", 3.0, "main function"),
            (r"\bprintf\s*\(", 2.0, "printf call"),
            (r"\b(malloc|free|sizeof)\b", 1.5, "C memory API"),
        ),
        suggest_keywords=("printf", "scanf", "malloc", "free", "NULL", "sizeof", "FILE", "fopen", "fclose"),
    ),
    LanguageSpec(
        "cpp",
        (".cpp", ".cc", ".cxx", ".hpp", ".hh"),
        (
            "namespace", "using", "std", "cout", "cin", "endl", "class", "public",
            "private", "protected", "virtual", "template", "typename", "new", "delete",
            "nullptr", "auto", "bool", "true", "false", "constexpr", "vector", "string",
            "include", "return", "if", "else", "for", "while",
        ),
        (
            (r"#include\s*<(iostream|vector|string|memory)>", 4.0, "C++ standard header"),
            (r"std::", 3.0, "std namespace"),
            (r"cout\s*<<", 3.0, "cout stream"),
            (r"\bnullptr\b", 2.0, "nullptr"),
        ),
        suggest_keywords=("std", "cout", "cin", "endl", "vector", "string", "nullptr", "auto", "size_t"),
    ),
    LanguageSpec(
        "csharp",
        (".cs",),
        (
            "using", "namespace", "class", "public", "private", "protected", "static",
            "void", "int", "string", "bool", "var", "new", "return", "if", "else",
            "foreach", "in", "async", "await", "Console", "true", "false", "null",
            "override", "virtual", "interface", "struct", "List",
        ),
        (
            (r"using\s+System", 3.0, "using System"),
            (r"Console\.(Write|Read)", 3.0, "Console API"),
            (r"\bpublic\s+class\b", 1.5, "public class"),
            (r"\basync\s+Task\b", 2.0, "async Task"),
        ),
        suggest_keywords=("Console", "String", "List", "Task", "async", "await", "var", "string"),
    ),
    LanguageSpec(
        "go",
        (".go",),
        (
            "package", "import", "func", "var", "const", "type", "struct", "interface",
            "map", "chan", "go", "defer", "select", "case", "switch", "for", "range",
            "if", "else", "return", "nil", "true", "false", "string", "int", "bool",
            "error", "fmt", "make", "len", "append",
        ),
        (
            (r"(?m)^package\s+\w+", 4.0, "package declaration"),
            (r"\bfunc\s+\w+\s*\(", 3.0, "func declaration"),
            (r":=", 2.0, "short variable declaration"),
            (r"\bfmt\.", 2.0, "fmt package"),
        ),
        suggest_keywords=("fmt", "error", "nil", "make", "len", "append", "Println", "Printf", "Sprintf"),
    ),
    LanguageSpec(
        "rust",
        (".rs",),
        (
            "fn", "let", "mut", "pub", "use", "mod", "struct", "enum", "trait", "impl",
            "for", "while", "loop", "if", "else", "match", "return", "self", "Self",
            "super", "crate", "async", "await", "move", "ref", "Some", "None", "Ok",
            "Err", "println", "macro_rules", "unsafe", "dyn", "u8", "u32", "u64",
            "i32", "i64", "String", "Vec", "Option", "Result",
        ),
        (
            (r"(?m)^\s*(pub\s+)?fn\s+\w+", 3.0, "fn declaration"),
            (r"println!\s*\(", 3.0, "println macro"),
            (r"\blet\s+mut\b", 2.0, "mutable binding"),
            (r"->\s*(Result|Option)", 2.0, "Result/Option return"),
        ),
        suggest_keywords=("println", "Vec", "String", "Option", "Result", "Some", "None", "Ok", "Err", "unwrap"),
    ),
    LanguageSpec(
        "ruby",
        (".rb",),
        (
            "def", "end", "class", "module", "require", "include", "attr_accessor",
            "if", "elsif", "else", "unless", "while", "until", "for", "in", "do",
            "return", "yield", "begin", "rescue", "ensure", "raise", "nil", "true",
            "false", "self", "puts", "each", "new",
        ),
        (
            (r"(?m)^\s*def\s+\w+", 2.0, "method definition"),
            (r"\bend\s*$", 1.0, "end keyword"),
            (r"\bputs\s+", 1.5, "puts call"),
            (r"\.each\s+do", 2.0, "each block"),
        ),
        suggest_keywords=("puts", "each", "map", "select", "reject", "nil", "require", "attr_accessor"),
    ),
    LanguageSpec(
        "php",
        (".php",),
        (
            "php", "function", "class", "public", "private", "protected", "static",
            "return", "if", "else", "elseif", "foreach", "for", "while", "echo",
            "print", "new", "use", "namespace", "require", "include", "true", "false",
            "null", "array", "isset", "empty", "this", "self",
        ),
        (
            (r"<\?php", 5.0, "PHP open tag"),
            (r"\$\w+\s*=", 1.5, "PHP variable"),
            (r"->", 0.5, "object operator"),
            (r"\becho\s+", 1.0, "echo"),
        ),
        suggest_keywords=("echo", "isset", "empty", "array", "function", "namespace", "require"),
    ),
    LanguageSpec(
        "sql",
        (".sql",),
        (
            "SELECT", "FROM", "WHERE", "INSERT", "INTO", "VALUES", "UPDATE", "DELETE",
            "CREATE", "TABLE", "ALTER", "DROP", "JOIN", "LEFT", "RIGHT", "INNER",
            "OUTER", "ON", "GROUP", "BY", "ORDER", "HAVING", "LIMIT", "AS", "AND",
            "OR", "NOT", "NULL", "PRIMARY", "KEY", "FOREIGN", "INDEX", "DISTINCT",
            "UNION", "EXISTS", "CASE", "WHEN", "THEN", "END",
        ),
        (
            (r"(?i)\bSELECT\b[\s\S]{0,80}\bFROM\b", 4.0, "SELECT ... FROM"),
            (r"(?i)\b(INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b", 3.0, "DML statement"),
            (r"(?i)\b(CREATE\s+TABLE|ALTER\s+TABLE)\b", 3.0, "DDL statement"),
            (r"(?i)\b(INNER|LEFT|RIGHT)\s+JOIN\b", 2.0, "JOIN clause"),
        ),
        case_insensitive=True,
        suggest_keywords=("SELECT", "FROM", "WHERE", "JOIN", "GROUP", "ORDER", "LIMIT", "NULL"),
    ),
    LanguageSpec(
        "shell",
        (".sh", ".bash", ".zsh"),
        (
            "echo", "cd", "ls", "mkdir", "rm", "cp", "mv", "cat", "grep", "sed",
            "awk", "export", "if", "then", "fi", "else", "for", "do", "done", "while",
            "function", "local", "return", "exit", "chmod", "find", "xargs",
        ),
        (
            (r"(?m)^#!.*\b(ba|z)?sh\b", 5.0, "shell shebang"),
            (r"(?m)^\s*(echo|export|cd|sudo)\s+", 1.5, "shell command"),
            (r"\$\{?\w+\}?", 1.0, "variable expansion"),
            (r"\|\s*(grep|awk|sed)", 2.0, "pipeline"),
        ),
        suggest_keywords=("echo", "export", "grep", "awk", "sed", "chmod", "find", "xargs", "sudo"),
    ),
    LanguageSpec(
        "html",
        (".html", ".htm"),
        ("html", "head", "body", "div", "span", "script", "style", "link", "meta", "title",
         "p", "a", "img", "button", "form", "input", "ul", "li", "table", "section",
         "header", "footer", "main", "nav"),
        (
            (r"(?i)</?(html|div|body|span|script|head)\b", 2.0, "HTML element"),
            (r"(?i)<[a-z][^>]*>", 1.0, "tag"),
            (r"(?i)\bclass=|id=|href=", 1.0, "HTML attribute"),
        ),
        case_insensitive=True,
    ),
    LanguageSpec(
        "css",
        (".css", ".scss"),
        ("color", "background", "display", "flex", "grid", "position", "margin",
         "padding", "border", "font", "width", "height", "transition", "transform",
         "media", "import", "root"),
        (
            (r"(?m)^\s*[.#]?[\w-]+\s*\{", 1.5, "CSS rule block"),
            (r"\b(color|background|margin|padding|display|flex)\s*:", 1.5, "CSS property"),
            (r"@media|@import", 2.0, "at-rule"),
        ),
        suggest_keywords=("color", "background", "display", "flex", "margin", "padding", "border"),
    ),
    LanguageSpec(
        "json",
        (".json",),
        ("true", "false", "null"),
        (
            (r"^\s*[\[{]", 1.5, "JSON root"),
            (r"\"[^\"]+\"\s*:", 1.5, "JSON key"),
        ),
        suggest_keywords=("true", "false", "null"),
    ),
    LanguageSpec(
        "yaml",
        (".yaml", ".yml"),
        ("true", "false", "null"),
        (
            (r"(?m)^\s*[\w-]+:\s", 1.0, "YAML mapping"),
            (r"(?m)^\s*-\s+\S", 1.0, "YAML sequence"),
        ),
        suggest_keywords=("true", "false", "null"),
    ),
)

LANGUAGE_SPECS = {spec.name: spec for spec in _LANGUAGE_SPECS}
EXTENSION_MAP = {
    extension: spec.name
    for spec in _LANGUAGE_SPECS
    for extension in spec.extensions
}
CODE_EXTENSIONS = {
    "python": ".py",
    "javascript": ".js",
    "typescript": ".ts",
    "java": ".java",
    "c": ".c",
    "cpp": ".cpp",
    "csharp": ".cs",
    "go": ".go",
    "rust": ".rs",
    "ruby": ".rb",
    "php": ".php",
    "sql": ".sql",
    "shell": ".sh",
    "html": ".html",
    "css": ".css",
    "json": ".json",
    "yaml": ".yaml",
    "text": ".txt",
}


@dataclass(frozen=True)
class LanguageGuess:
    language: str
    confidence: float
    evidence: tuple[str, ...] = ()


def _keyword_counts(text: str, case_insensitive: bool) -> Counter:
    tokens = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text)
    if case_insensitive:
        tokens = [token.upper() for token in tokens]
    return Counter(tokens)


def detect_language(text: str, filename: str = "") -> LanguageGuess:
    """Best-effort, evidence-backed source-language classification."""
    if not text.strip():
        return LanguageGuess("text", 0.0, ())

    suffix = ""
    if filename:
        suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    extension_language = EXTENSION_MAP.get(suffix)

    scores: dict[str, float] = {}
    evidence: dict[str, list[str]] = {}
    for spec in _LANGUAGE_SPECS:
        score = 0.0
        reasons: list[str] = []
        counts = _keyword_counts(text, spec.case_insensitive)
        hit_keywords: list[str] = []
        for keyword in spec.keywords:
            key = keyword.upper() if spec.case_insensitive else keyword
            hits = counts.get(key, 0)
            if hits:
                weight = 1.4 if keyword in {"def", "class", "function", "const", "package",
                                            "func", "fn", "public", "select"} else 0.55
                score += weight * min(hits, 3)
                hit_keywords.append(keyword)
        if hit_keywords:
            reasons.append("keywords: " + ", ".join(hit_keywords[:5]))
        for pattern, weight, label in spec.patterns:
            flags = re.IGNORECASE if spec.case_insensitive else 0
            if re.search(pattern, text, flags):
                score += weight
                reasons.append(label)
        if extension_language == spec.name:
            score += 8.0
            reasons.insert(0, f"filename extension {suffix}")
        if score > 0:
            scores[spec.name] = score
            evidence[spec.name] = reasons

    if not scores:
        return LanguageGuess("text", 0.35, ("no source-language signals found",))

    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    best_language, best_score = ranked[0]
    second_score = ranked[1][1] if len(ranked) > 1 else 0.0
    if best_score < 2.5:
        return LanguageGuess("text", 0.45, ("signals below detection threshold",))

    confidence = best_score / (best_score + 5.0)
    if second_score and abs(best_score - second_score) < 0.5:
        confidence *= 0.8
    confidence = min(0.97, confidence)
    reasons = evidence.get(best_language, [])[:4]
    if extension_language and extension_language != best_language:
        reasons = [f"content resembles {best_language} (extension suggests {extension_language})"] + reasons
    return LanguageGuess(best_language, round(confidence, 3), tuple(reasons))


@dataclass
class NormalizationChange:
    kind: str
    original: str
    replacement: str
    count: int
    lines: list[int]

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "original": self.original,
            "replacement": self.replacement,
            "count": self.count,
            "lines": self.lines[:20],
        }


@dataclass
class TokenSpan:
    line_index: int
    token: str
    start: int
    end: int
    confidence: float
    reasons: tuple[str, ...] = ()
    suspicious: bool = False

    def to_dict(self) -> dict:
        return {
            "line_index": self.line_index,
            "token": self.token,
            "start": self.start,
            "end": self.end,
            "confidence": round(self.confidence, 1),
            "reasons": list(self.reasons),
            "suspicious": self.suspicious,
        }


@dataclass
class CodeView:
    text: str
    language: str
    language_confidence: float
    language_evidence: list[str]
    is_code_like: bool
    extension: str
    indent_unit: str
    indent_width: int
    indents: list[int]
    indent_method: str
    normalizations: list[NormalizationChange]
    warnings: list[str]
    uncertain_tokens: list[TokenSpan]
    source: str = "ocr+layout_geometry"

    def to_dict(self) -> dict:
        return {
            "text": self.text,
            "language": self.language,
            "language_confidence": self.language_confidence,
            "language_evidence": self.language_evidence,
            "is_code_like": self.is_code_like,
            "extension": self.extension,
            "indent_unit": self.indent_unit,
            "indent_width": self.indent_width,
            "indents": self.indents,
            "indent_method": self.indent_method,
            "normalizations": [item.to_dict() for item in self.normalizations],
            "warnings": self.warnings,
            "uncertain_tokens": [item.to_dict() for item in self.uncertain_tokens],
            "source": self.source,
        }


UNICODE_PUNCTUATION = {
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2010": "-",
    "\u2011": "-",
    "\u2012": "-",
    "\u2013": "-",
    "\u2014": "-",
    "\u2015": "-",
    "\u2212": "-",
    "\u00a0": " ",
    "\u2026": "...",
    "\u00ad": "",
    "\u00a6": "|",
    "\uff5c": "|",
    "\u02dc": "~",
    "\u2032": "'",
    "\u2033": '"',
    "\u00d7": "x",
    "\u00f7": "/",
    "\uff1a": ":",
    "\uff08": "(",
    "\uff09": ")",
    "\uff0c": ",",
    "\uff1b": ";",
    "\u3002": ".",
}

_C_LIKE = {"javascript", "typescript", "java", "c", "cpp", "csharp", "go", "rust", "php"}
_HASH_COMMENT = {"python", "shell", "ruby", "php", "yaml"}
_TRIPLE_QUOTES = {'"""', "'''"}


def check_bracket_balance(text: str, language: str) -> tuple[dict[str, int], list[str]]:
    """Cheap structural sanity check that ignores most strings and comments."""
    pairs = {")": "(", "]": "[", "}": "{"}
    stack: list[tuple[int, str]] = []
    issues: list[str] = []
    counts = {"(": 0, ")": 0, "[": 0, "]": 0, "{": 0, "}": 0}
    in_single = False
    in_double = False
    in_backtick = False
    in_triple = ""
    in_block_comment = False
    escaped = False

    c_like = language in _C_LIKE
    hash_comment = language in _HASH_COMMENT
    sql = language == "sql"

    for lineno, line in enumerate(text.splitlines(), 1):
        index = 0
        in_line_comment = False
        while index < len(line):
            character = line[index]
            pair = line[index:index + 2]
            triple = line[index:index + 3]

            if in_block_comment:
                if pair == "*/":
                    in_block_comment = False
                    index += 2
                    continue
                index += 1
                continue
            if in_line_comment:
                break
            if in_triple:
                if triple == in_triple:
                    in_triple = ""
                    index += 3
                    continue
                index += 1
                continue
            if escaped:
                escaped = False
                index += 1
                continue
            if character == "\\" and (in_single or in_double or in_backtick):
                escaped = True
                index += 1
                continue

            if in_single:
                if character == "'":
                    in_single = False
                index += 1
                continue
            if in_double:
                if character == '"':
                    in_double = False
                index += 1
                continue
            if in_backtick:
                if character == "`":
                    in_backtick = False
                index += 1
                continue

            if language in {"python", "ruby"} and triple in _TRIPLE_QUOTES:
                in_triple = triple
                index += 3
                continue
            if pair == "/*" and c_like:
                in_block_comment = True
                index += 2
                continue
            if pair == "//" and c_like:
                in_line_comment = True
                break
            if pair == "--" and sql:
                in_line_comment = True
                break
            if character == "#" and hash_comment and not (
                language == "php" and index > 0 and line[index - 1] == "<"
            ):
                in_line_comment = True
                break
            if character == "<" and line[index:index + 4] == "<!--":
                closing = line.find("-->", index + 4)
                if closing == -1:
                    break
                index = closing + 3
                continue
            if character == "'":
                in_single = True
                index += 1
                continue
            if character == '"':
                in_double = True
                index += 1
                continue
            if character == "`" and language in {"javascript", "typescript", "shell"}:
                in_backtick = True
                index += 1
                continue

            if character in counts:
                counts[character] += 1
            if character in "([{":
                stack.append((lineno, character))
            elif character in ")]}":
                expected = pairs[character]
                if not stack:
                    issues.append(f"line {lineno}: unexpected '{character}'")
                elif stack[-1][1] != expected:
                    issues.append(
                        f"line {lineno}: '{character}' does not match '{stack[-1][1]}' "
                        f"opened on line {stack[-1][0]}"
                    )
                    stack.pop()
                else:
                    stack.pop()
            index += 1

    if in_triple:
        issues.append(f"unterminated {in_triple} string (possible OCR quote/symbol error)")
    if in_block_comment:
        issues.append("unterminated block comment (possible OCR symbol error)")
    if in_single or in_double or in_backtick:
        quote = "'" if in_single else '"' if in_double else "`"
        issues.append(f"unterminated string starting with {quote} (possible OCR symbol error)")
    for lineno, character in stack[-5:]:
        issues.append(f"line {lineno}: unclosed '{character}'")
    if issues:
        issues = issues[:8]
    return counts, issues


def _glyph_metrics(page: FusedPage) -> tuple[float, float]:
    widths: list[float] = []
    lefts: list[float] = []
    for line in page.lines:
        if not line.text.strip():
            continue
        lefts.append(line.bbox.x)
        for word in line.words:
            if len(word.text) >= 1 and word.bbox.width > 0:
                widths.append(word.bbox.width / max(1, len(word.text)))
    char_width = median(widths) if widths else 0.01
    # Ignore a single speck of noise far to the left.
    lefts.sort()
    if len(lefts) >= 4:
        baseline = lefts[max(0, int(len(lefts) * 0.1) - 1)]
    else:
        baseline = lefts[0] if lefts else 0.0
    return max(char_width, 1e-4), baseline


def _build_uncertain_tokens(
    rendered_lines: list[str],
    page: FusedPage,
    threshold: float,
    flags: list[tuple[int, int, int, str, str]] | None = None,
    limit: int = 300,
) -> list[TokenSpan]:
    spans: dict[tuple[int, int, int], TokenSpan] = {}
    word_confidence: dict[tuple[int, int, int], float] = {}
    review_symbols = set("{}[]()_|:;\\`~")

    for line_index, line_text in enumerate(rendered_lines):
        if line_index >= len(page.lines):
            break
        cursor = 0
        for word in page.lines[line_index].words:
            token = word.text.strip()
            if not token:
                continue
            found = line_text.find(token, cursor)
            if found < 0:
                normalised_token = "".join(
                    UNICODE_PUNCTUATION.get(character, character) for character in token
                )
                found = line_text.find(normalised_token, cursor)
                if found >= 0:
                    token = normalised_token
            if found < 0:
                continue
            start = found
            end = start + len(token)
            cursor = end
            word_confidence[(line_index, start, end)] = word.confidence
            if word.confidence >= threshold:
                continue
            has_alnum = any(character.isalnum() for character in token)
            has_review_symbol = any(character in review_symbols for character in token)
            if not has_alnum and not has_review_symbol:
                continue
            if len(token) < 2 and not has_review_symbol:
                continue
            spans[(line_index, start, end)] = TokenSpan(
                line_index=line_index,
                token=token,
                start=start,
                end=end,
                confidence=word.confidence,
            )

    for line_index, start, end, token, reason in flags or []:
        enclosing = next(
            (
                key
                for key in spans
                if key[0] == line_index and key[1] <= start and end <= key[2]
            ),
            None,
        )
        if enclosing is not None:
            existing = spans[enclosing]
            existing.reasons = tuple(dict.fromkeys((*existing.reasons, reason)))
            existing.suspicious = True
            continue
        confidence = next(
            (
                value
                for (line, word_start, word_end), value in word_confidence.items()
                if line == line_index and word_start <= start and end <= word_end
            ),
            0.0,
        )
        key = (line_index, start, end)
        spans[key] = TokenSpan(
            line_index=line_index,
            token=token,
            start=start,
            end=end,
            confidence=confidence,
            reasons=(reason,),
            suspicious=True,
        )

    ordered = sorted(spans.values(), key=lambda span: (span.line_index, span.start))
    return ordered[:limit]


def _code_mask(line: str, language: str) -> list[bool]:
    """Mark characters that are code (outside quotes and line comments)."""
    mask = [True] * len(line)
    quote = ""
    escaped = False
    c_like = language in _C_LIKE
    hash_comment = language in _HASH_COMMENT
    index = 0
    while index < len(line):
        character = line[index]
        if quote:
            mask[index] = False
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == quote:
                quote = ""
            index += 1
            continue
        if c_like and line.startswith("//", index):
            for position in range(index, len(line)):
                mask[position] = False
            break
        if language == "sql" and line.startswith("--", index):
            for position in range(index, len(line)):
                mask[position] = False
            break
        if character == "#" and hash_comment and not (
            language == "php" and index > 0 and line[index - 1] == "<"
        ):
            for position in range(index, len(line)):
                mask[position] = False
            break
        if character in {"'", '"'} or (
            character == "`" and language in {"javascript", "typescript", "shell", "ruby"}
        ):
            mask[index] = False
            quote = character
            index += 1
            continue
        index += 1
    return mask


_CONFUSION_SUBSTITUTIONS = (
    ("rn", "m"),
    ("m", "rn"),
    ("vv", "w"),
    ("w", "vv"),
    ("cl", "d"),
    ("d", "cl"),
    ("0", "o"),
    ("1", "l"),
    ("1", "i"),
    ("5", "s"),
    ("8", "b"),
    ("|", "l"),
    ("|", "i"),
)


def _near_miss_keyword(token: str, language: str) -> str | None:
    spec = LANGUAGE_SPECS.get(language)
    if spec is None:
        return None
    if not 3 <= len(token) <= 24:
        return None
    keywords = set(spec.keywords) | set(spec.suggest_keywords)
    if spec.case_insensitive:
        keywords = {keyword.upper() for keyword in keywords}
        candidate = token.upper()
    else:
        candidate = token
    if candidate in keywords:
        return None
    for original, replacement in _CONFUSION_SUBSTITUTIONS:
        variant = candidate.replace(original, replacement)
        if variant != candidate and variant in keywords:
            return variant
    return None


_PY_HEADER = re.compile(
    r"^\s*(async\s+def|def|class|if|elif|else|for|while|try|except|finally|with|match|case)\b"
)
_BACKTICK_INVALID = {"python", "java", "c", "cpp", "csharp", "go", "rust"}
_BACKSLASH_ESCAPE_LANGUAGES = {"shell"}


def _symbol_checks(
    rendered_lines: list[str], language: str
) -> tuple[list[str], list[tuple[int, int, int, str, str]]]:
    """Language-aware symbol audit. Returns warnings and flagged spans.

    Flags are review hints only: the code text is never rewritten. Each tuple is
    ``(line_index, start, end, token, reason)`` in final rendered coordinates.
    """
    warnings: list[str] = []
    flags: list[tuple[int, int, int, str, str]] = []

    for line_index, line in enumerate(rendered_lines):
        mask = _code_mask(line, language)

        for match in re.finditer(r"[|Il1]{2,}", line):
            if not all(mask[position] for position in range(match.start(), match.end())):
                continue
            characters = set(match.group())
            if len(characters & set("|Il1")) >= 2:
                flags.append(
                    (
                        line_index,
                        match.start(),
                        match.end(),
                        match.group(),
                        "ambiguous vertical characters (|, I, l, 1)",
                    )
                )

        for match in re.finditer(r"\b\d*[Oo]\d+[A-Za-z0-9]*\b|\b\d+[Oo][A-Za-z0-9]*\b", line):
            if not all(mask[position] for position in range(match.start(), match.end())):
                continue
            flags.append(
                (
                    line_index,
                    match.start(),
                    match.end(),
                    match.group(),
                    "letter 'O' inside a number (likely '0')",
                )
            )

        if language not in {"c", "cpp", "java", "csharp"}:
            for match in re.finditer(r"\b\d+[lI]\b", line):
                if not all(mask[position] for position in range(match.start(), match.end())):
                    continue
                flags.append(
                    (
                        line_index,
                        match.start(),
                        match.end(),
                        match.group(),
                        "letter after digits (likely a misread digit)",
                    )
                )

        if language == "python" and _PY_HEADER.match(line):
            semicolons = [
                position
                for position, character in enumerate(line)
                if character == ";" and mask[position]
            ]
            if semicolons:
                first = semicolons[0]
                colon_before = any(
                    line[position] == ":" and mask[position] for position in range(first)
                )
                if not colon_before:
                    flags.append(
                        (
                            line_index,
                            first,
                            first + 1,
                            ";",
                            "block header has ';' where ':' is expected",
                        )
                    )

        if language in _BACKTICK_INVALID:
            for position, character in enumerate(line):
                if character == "`" and mask[position]:
                    flags.append(
                        (
                            line_index,
                            position,
                            position + 1,
                            "`",
                            f"backtick is not valid {language} syntax",
                        )
                    )

        if language not in _BACKSLASH_ESCAPE_LANGUAGES:
            last_code = max(
                (position for position, is_code in enumerate(mask) if is_code),
                default=-1,
            )
            for position, character in enumerate(line):
                if character != "\\" or not mask[position]:
                    continue
                if position == last_code:
                    continue
                flags.append(
                    (
                        line_index,
                        position,
                        position + 1,
                        "\\",
                        "backslash outside a string (likely a misread symbol)",
                    )
                )

        for match in re.finditer(r"[A-Za-z_|][A-Za-z0-9_|]*", line):
            if not all(mask[position] for position in range(match.start(), match.end())):
                continue
            keyword = _near_miss_keyword(match.group(), language)
            if keyword:
                flags.append(
                    (
                        line_index,
                        match.start(),
                        match.end(),
                        match.group(),
                        f"looks like the keyword '{keyword}'",
                    )
                )

    if flags:
        examples = "; ".join(
            f"line {line + 1} '{token}' ({reason})"
            for line, _, _, token, reason in flags[:4]
        )
        warnings.append(
            f"{len(flags)} token(s) look like likely OCR symbol or keyword confusions. "
            f"They are flagged for review and were not rewritten: {examples}."
        )
    return warnings, flags


def build_code_view(
    page: FusedPage,
    settings: CodeSettings,
    *,
    filename: str = "",
    mode: str = "auto",
    uncertainty_threshold: float = 60.0,
) -> CodeView:
    guess = (
        detect_language(page.text, filename)
        if settings.detect_language
        else LanguageGuess("text", 0.0, ("language detection disabled",))
    )
    is_code_like = guess.language not in {"text"} and guess.confidence >= 0.4
    apply_layout = settings.enabled and (
        mode == "code" or (mode == "auto" and is_code_like)
    )

    char_width, baseline_x = _glyph_metrics(page)
    indents: list[int] = []
    rendered_lines: list[str] = []
    warnings: list[str] = []

    for line in page.lines:
        text = line.text
        indent = 0
        if apply_layout and text.strip():
            raw_indent = (line.bbox.x - baseline_x) / char_width
            indent = max(0, min(settings.max_indent, int(round(raw_indent))))
            nearest = int(round(indent / settings.indent_width)) * settings.indent_width
            if abs(indent - nearest) <= 1:
                indent = nearest
        indents.append(indent)
        if settings.indent_unit == "tabs":
            prefix = "\t" * (indent // settings.indent_width) + " " * (indent % settings.indent_width)
        else:
            prefix = " " * indent
        rendered_lines.append(prefix + text)

    text = "\n".join(rendered_lines).rstrip()

    normalizations: list[NormalizationChange] = []
    if settings.normalize_unicode_punctuation and is_code_like:
        counts: dict[tuple[str, str], Counter] = {}
        lines_by_pair: dict[tuple[str, str], set[int]] = {}
        output_lines: list[str] = []
        for line_index, line in enumerate(text.splitlines()):
            rebuilt: list[str] = []
            for character in line:
                replacement = UNICODE_PUNCTUATION.get(character)
                if replacement is None:
                    rebuilt.append(character)
                    continue
                key = (character, replacement)
                counts.setdefault(key, Counter())[character] += 1
                lines_by_pair.setdefault(key, set()).add(line_index + 1)
                rebuilt.append(replacement)
            output_lines.append("".join(rebuilt))
        text = "\n".join(output_lines)
        for (original, replacement), counter in counts.items():
            normalizations.append(
                NormalizationChange(
                    kind="unicode_punctuation",
                    original=original,
                    replacement=replacement,
                    count=sum(counter.values()),
                    lines=sorted(lines_by_pair[(original, replacement)]),
                )
            )
        if normalizations:
            warnings.append(
                "Unicode punctuation was normalised to ASCII; see the change log "
                "(raw OCR text is unchanged)."
            )

    if not page.has_text:
        warnings.append("No text was detected; nothing can be exported.")
    symbol_flags: list[tuple[int, int, int, str, str]] = []
    if is_code_like:
        _, bracket_issues = check_bracket_balance(text, guess.language)
        if bracket_issues:
            warnings.append(
                "Possible bracket imbalance (OCR errors can cause this): "
                + "; ".join(bracket_issues[:4])
            )
        symbol_warnings, symbol_flags = _symbol_checks(text.splitlines(), guess.language)
        warnings.extend(symbol_warnings)
    elif mode == "code":
        warnings.append(
            "Code mode was requested but the content does not look like source code; "
            "indentation is still reconstructed geometrically."
        )

    uncertain = _build_uncertain_tokens(
        text.splitlines(), page, uncertainty_threshold, symbol_flags
    )
    extension = CODE_EXTENSIONS.get(guess.language, ".txt")
    logger.debug(
        "Code view language=%s conf=%.2f indent=%s lines=%d uncertain=%d",
        guess.language,
        guess.confidence,
        apply_layout,
        len(page.lines),
        len(uncertain),
    )
    return CodeView(
        text=text,
        language=guess.language,
        language_confidence=guess.confidence,
        language_evidence=list(guess.evidence),
        is_code_like=is_code_like,
        extension=extension,
        indent_unit=settings.indent_unit,
        indent_width=settings.indent_width,
        indents=indents,
        indent_method=(
            "estimated from word x-offsets divided by median glyph width, "
            f"snapped toward multiples of {settings.indent_width} when within 1 space"
            if apply_layout
            else "not applied (document mode or non-code content)"
        ),
        normalizations=normalizations,
        warnings=warnings,
        uncertain_tokens=uncertain,
    )


def suggestable_keywords(language: str) -> tuple[str, ...]:
    spec = LANGUAGE_SPECS.get(language)
    if spec is None:
        return ()
    combined = tuple(dict.fromkeys(spec.keywords + spec.suggest_keywords))
    return combined
