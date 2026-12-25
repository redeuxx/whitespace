import json
import re

# Mapping from Pygments lexer aliases to highlight.js language names
PYGMENTS_TO_HLJS = {
    'python': 'python', 'python3': 'python', 'py': 'python',
    'javascript': 'javascript', 'js': 'javascript',
    'typescript': 'typescript', 'ts': 'typescript',
    'html': 'html', 'xml': 'xml',
    'css': 'css', 'scss': 'scss', 'sass': 'scss',
    'java': 'java', 'kotlin': 'kotlin',
    'c': 'c', 'cpp': 'cpp', 'c++': 'cpp',
    'csharp': 'csharp', 'c#': 'csharp',
    'go': 'go', 'golang': 'go',
    'rust': 'rust',
    'ruby': 'ruby', 'rb': 'ruby',
    'php': 'php',
    'swift': 'swift',
    'bash': 'shell', 'sh': 'shell', 'shell': 'shell',
    'powershell': 'powershell', 'ps1': 'powershell',
    'sql': 'sql',
    'json': 'json',
    'yaml': 'yaml', 'yml': 'yaml',
    'toml': 'ini',
    'markdown': 'markdown', 'md': 'markdown',
    'dockerfile': 'dockerfile',
    'makefile': 'makefile',
    'lua': 'lua',
    'perl': 'perl',
    'r': 'r',
    'scala': 'scala',
    'haskell': 'haskell',
    'elixir': 'elixir',
    'erlang': 'erlang',
    'clojure': 'clojure',
    'dart': 'dart',
    'vim': 'vim',
    'nginx': 'nginx',
    'apache': 'apache',
    'ini': 'ini', 'cfg': 'ini',
    'diff': 'diff', 'patch': 'diff',
    'latex': 'latex', 'tex': 'latex',
    'text': 'plaintext', 'plain': 'plaintext',
    'gas': 'x86asm', 'asm': 'x86asm', 'nasm': 'x86asm',
}

HLJS_LANGUAGES = sorted({
    'plaintext', 'python', 'javascript', 'typescript', 'html', 'xml',
    'css', 'scss', 'java', 'kotlin', 'c', 'cpp', 'csharp', 'go',
    'rust', 'ruby', 'php', 'swift', 'shell', 'powershell', 'sql',
    'json', 'yaml', 'ini', 'markdown', 'dockerfile', 'makefile',
    'lua', 'perl', 'r', 'scala', 'haskell', 'elixir', 'erlang',
    'clojure', 'dart', 'vim', 'nginx', 'apache', 'diff', 'latex',
    'x86asm',
})

# Languages missing from the common highlight.js bundle in base.html. Each needs its own
# script, given here as the integrity hash cdnjs publishes for 11.9.0.
HLJS_EXTRA_SRI = {
    'apache': 'sha512-I2n2M3wONLlHjeqY7gTxE0hgu3AMeKO68+vBtfjp5onoRy/0J6ghcpS6pqtRG4eRessKN8cbH9N2CnYBWCLoGA==',
    'clojure': 'sha512-KaEPWVghlkqO036k5Mrh5xEYznAGnzWWx7fpcWVGTsLlCtcovEXZy7wOkQQJk8JLRWR0pAOTI38os+rhQxflxg==',
    'dart': 'sha512-xLkCPLQ74YZ17mkq6WJX4VcAH+D+fbtYxEcwKEENJtuUgMdt2A8aacH2dd1ZQVQyQHCPtIAQFaXrknvFpztpbg==',
    'dockerfile': 'sha512-y0uGK4Ql/eJrIn2uOu2Hfc/3wnQpAHlEF58pL7akgWaVnuOJ8D5Aal/VPRKyMGADVuAavg1yVdLUpn9PlnGmYA==',
    'elixir': 'sha512-3EUaMUg273axyeDmyXAM/sgmgO6iL/iZOMbl2lybNvL1pMa+mMx3qpdkp7mrTOqXoazWGXtPSmhsvJP2ArIiRw==',
    'erlang': 'sha512-dyluxpGBn7tD2bL0njuK65lhdpNLg4DwqXZqyIGZxSCW3cbbPI3CLDEwowAsIfg9/sS5G5Kv9smgnn0OWWj4Aw==',
    'haskell': 'sha512-BLdZOnIuKk+IzhLlZ717U+NlMPDI0kb/F6CcaYZHT9j73TLHEHKIVFeG5jl5EBGylm5cGaELO6N64cIZjk8H2g==',
    'latex': 'sha512-kK//jFMyHXh0McwOv/b3F966UAnHZ1W8sfznS0dhX+gd6yvrPkOi+Fo8dcEBGQGXh4p0k7jquEnv16FybB4T5Q==',
    'nginx': 'sha512-8IL2n2grBY6xisj2Mk+31yI1tw6zoYdH+MsZbD+lpU8poLYhuUw78HDEXgSaSFuHD8++94Adra1Z97sgAdX91g==',
    'powershell': 'sha512-jWH48mwjihORkGHkvD8l0E/MtDgvY0C69eaYitXkI28ZneLUso2I3PgrN8lNnF3esiwHIFy0QODZy7ypmo9Flg==',
    'scala': 'sha512-0+aCiPXDYGS6AB690Q8UQsyo4J2CBFkOMd3WD74f4O6qqFMAP+oNRmCKwcKPoQUWcccO4TV/dUxs3BcuzbWgqQ==',
    'vim': 'sha512-WQeMoFdBHLoCUf84PnXl0ZCHn6mMrMM0mO1XWKpQ0Q3SZjxMg/jZLcJ9NjwAaUH+dvuLipOlPTkGSuubEJdnFw==',
    'x86asm': 'sha512-PsyL9V1oGfx9uQV60+pJM/GpWAefAPX7sdnE2rQ/jILKHxZCk2TPHMHLOSoihzaatNHpBzksS0EpMqnBXC7XGg==',
}


def _pygments_detect(text):
    """Score curated Pygments lexers and return the best hljs name, or None."""
    from pygments.lexers import get_lexer_by_name
    from pygments.util import ClassNotFound

    best_score = 0.0
    best_hljs = None
    seen_classes = set()

    for pygments_name, hljs_name in PYGMENTS_TO_HLJS.items():
        if hljs_name == 'plaintext':
            continue
        try:
            lexer = get_lexer_by_name(pygments_name)
        except ClassNotFound:
            continue
        cls = type(lexer)
        if cls in seen_classes:
            continue
        seen_classes.add(cls)
        score = cls.analyse_text(text)

        # PythonLexer.analyse_text returns 1.0 for any content containing
        # 'import ', which causes false positives for Go, Java, Swift, etc.
        # Only trust its score when there is an actual Python shebang.
        if hljs_name == 'python' and score > 0:
            if not re.search(r'python', text[:50]):
                score = 0.0

        if score > best_score:
            best_score = score
            best_hljs = hljs_name

    return best_hljs if best_score >= 0.1 else None


def _manual_detect(text):
    """
    Pattern-based fallback for languages Pygments has no heuristics for.
    Each check requires multiple independent signals to reduce false positives.
    Ordered from most-specific to least-specific within ambiguous language groups.
    """
    M = re.MULTILINE

    # JSON - parse-based, unambiguous
    stripped = text.strip()
    if stripped and stripped[0] in ('{', '['):
        try:
            json.loads(stripped)
            return 'json'
        except (ValueError, json.JSONDecodeError):
            pass

    # SQL - require compound statement starters anchored to line beginnings;
    # bare keywords like SELECT/FROM/TABLE are common React/MUI component names in TSX
    if re.search(
        r'^[ \t]*(SELECT\s+[\w*]|INSERT\s+INTO\s+\w|DELETE\s+FROM\s+\w|'
        r'CREATE\s+TABLE\s+\w|DROP\s+TABLE\s+\w|ALTER\s+TABLE\s+\w|'
        r'UPDATE\s+\w+\s+SET\s+\w)',
        text, re.IGNORECASE | re.MULTILINE
    ):
        return 'sql'

    # Dockerfile
    if re.search(r'^FROM\s+\S+', text, M) and \
       re.search(r'^(RUN|CMD|COPY|ADD|EXPOSE|ENV|ENTRYPOINT)\b', text, M):
        return 'dockerfile'

    # Python (no shebang) - requires Python-specific patterns not shared with other languages
    if (re.search(r'\bdef\s+\w+\s*\(self[,)]', text) or
        re.search(r'if\s+__name__\s*==\s*["\']__main__["\']', text) or
        re.search(r'@(classmethod|staticmethod|property)\b', text)) and \
       re.search(r'\bdef\s+\w+\s*\(', text):
        return 'python'

    # Assembly - must run before C/C++ because GAS-syntax assembly files often
    # use #include for macro headers (e.g. RISC-V/ARM test suites).
    # .section/.globl at line-start are essentially exclusive to assemblers;
    # two or more GAS pseudo-op directives is a reliable signal.
    _ASM_DIRECTIVES = r'^[ \t]*\.(section|text|data|bss|global|globl|macro|endm|align|balign|byte|word|long|quad|fill|skip|space|zero|equ|set|type|size|string|asciz|ascii)\b'
    if re.search(_ASM_DIRECTIVES, text, M):
        if re.search(r'^[ \t]*\.(macro|endm)\b', text, M) or \
           len(re.findall(_ASM_DIRECTIVES, text, M)) >= 2:
            return 'x86asm'

    # C / C++ - #include is unique to the C family; check before CSS/SCSS
    if re.search(r'^#include\s*[<"]', text, M):
        if re.search(r'\b(cout\b|cin\b|std::|namespace\s+\w|template\s*<|#include\s*<(iostream|vector|string|map|algorithm)>)', text):
            return 'cpp'
        return 'c'

    # Go - `package` declaration is unique to Go
    if re.search(r'^package\s+\w+', text, M) and \
       re.search(r'\bfunc\s+\w+', text):
        return 'go'

    # Rust - fn + at least one Rust-specific token
    if re.search(r'\bfn\s+\w+\s*[(<]', text) and \
       re.search(r'\b(let\s+mut|println!|impl\s+\w|use\s+std::|#\[derive)', text):
        return 'rust'

    # C# - before Java since both use `public class`
    if re.search(r'\busing\s+System[\s;]', text) or \
       (re.search(r'\bnamespace\s+\w+', text) and
        re.search(r'\bpublic\s+(class|interface|enum)\s+\w+', text)):
        return 'csharp'

    # Java - public class/interface + Java stdlib imports or System.out
    if re.search(r'\bpublic\s+(class|interface|enum)\s+\w+', text) and \
       (re.search(r'\bimport\s+java\.', text) or
        re.search(r'System\.out\.|System\.err\.', text)):
        return 'java'

    # Kotlin - `fun` keyword + val/var with type or data class
    if re.search(r'\bfun\s+\w+\s*[(<(]', text) and \
       re.search(r'\b(val|var)\s+\w+\s*[:=]|data\s+class\s+\w+', text):
        return 'kotlin'

    # Scala
    if re.search(r'\bdef\s+\w+[^:\n]{0,500}:', text) and \
       re.search(r'\b(object|trait|case\s+class)\s+\w+', text):
        return 'scala'

    # Swift - func + Swift-specific patterns
    # (?:<[^>]*>)? allows for generic type parameters between name and (
    if re.search(r'\bfunc\s+\w+(?:<[^>]*>)?\s*\(', text) and \
       re.search(r'\b(guard\s+let|if\s+let|@\w+\b|var\s+\w+\s*[:=])', text) and \
       not re.search(r'^package\s+\w+', text, M):
        return 'swift'

    # TypeScript - before JS; requires type annotations or TS-specific keywords
    if re.search(r'\b(interface|type)\s+\w+[\s{<]', text) and \
       re.search(r':\s*(string|number|boolean|any|void|never|unknown)\b', text):
        return 'typescript'
    if re.search(r':\s*(string|number|boolean)\b', text) and \
       re.search(r'\b(const|let|var)\s+\w+\s*:', text) and \
       re.search(r'\b(import|export)\b', text):
        return 'typescript'
    # TSX: React-specific TS types or JSX return with TS annotations
    if re.search(r':\s*React\.(FC|Component|ReactNode|ReactElement|CSSProperties)\b', text) or \
       (re.search(r'\b(React\.FC|JSX\.Element)\b', text) and
        re.search(r'\b(const|let|function)\s+\w+', text)):
        return 'typescript'

    # JavaScript / JSX - const/let/var + JS-specific patterns or React JSX
    if re.search(r'\b(const|let|var)\s+\w+\s*=', text) and \
       re.search(r'\b(function\s*\(|=>\s*\{|require\s*\(|module\.exports|console\.)', text):
        return 'javascript'
    # JSX without TS: React import + JSX syntax
    if re.search(r'\bfrom\s+["\']react["\']', text, re.IGNORECASE) and \
       re.search(r'return[\s(]*<[A-Z]\w*[\s/>]', text):
        return 'javascript'

    # Elixir - defmodule is unique; must come before Ruby (both use def/end)
    if re.search(r'\bdefmodule\s+\w+', text) and \
       re.search(r'\bdef\s+\w+', text):
        return 'elixir'

    # Ruby - def + end (Lua uses function, not def)
    if re.search(r'\bdef\s+\w+', text) and \
       re.search(r'\bend\b', text) and \
       re.search(r'\b(puts|require|attr_|do\s*\|)', text):
        return 'ruby'

    # Lua
    if re.search(r'\bfunction\s+\w+\s*\(', text) and \
       re.search(r'\bend\b', text) and \
       re.search(r'\b(local\s+\w+|require\s*[("\'"]|print\s*\()', text):
        return 'lua'

    # Haskell - type signatures and do-notation
    if re.search(r'::\s*\w+(\s+->\s*\w+)+', text) and \
       re.search(r'\b(module\s+\w+|import\s+Data\.|where\b)', text):
        return 'haskell'

    # Erlang - -module declaration
    if re.search(r'^-module\s*\(', text, M) and \
       re.search(r'^-export\s*\(', text, M):
        return 'erlang'

    # Clojure - S-expression with defn/def
    if re.search(r'^[ \t]*\(def(n|module|record|protocol)?\s+', text, M):
        return 'clojure'

    # Dart
    if re.search(r'\bvoid\s+main\s*\(\s*\)', text) and \
       re.search(r'\b(print\s*\(|import\s+["\']dart:)', text):
        return 'dart'

    # PowerShell - cmdlet syntax or $variable declarations
    if re.search(r'\$\w+\s*=', text) and \
       re.search(r'\b(Write-Host|Get-|Set-|New-|Remove-|Invoke-|-Param\b|\[Parameter)', text):
        return 'powershell'

    # nginx config - before SCSS (nested braces trigger SCSS's nested-rule check)
    if re.search(r'\b(server|location|upstream)\s*\{', text) and \
       re.search(r'\b(listen|proxy_pass|root|index)\s+', text):
        return 'nginx'

    # Apache config - before Pygments fallback (Pygments scores apache config as XML)
    if re.search(r'<(VirtualHost|Directory|Location|Files)\b', text) and \
       re.search(r'\b(ServerName|DocumentRoot|AllowOverride|RewriteRule)\b', text):
        return 'apache'

    # SCSS - $variable: value syntax is the only unambiguous SCSS signal;
    # nested braces alone match C/C++/nginx/etc. so that heuristic is dropped
    if re.search(r'^[ \t]*\$\w+\s*:', text, M):
        return 'scss'

    # CSS - selector block + at least one recognisable CSS property
    _CSS_PROPS = r'\b(color|font|margin|padding|border|background|display|width|height|position|top|left|right|bottom|flex|grid|overflow|opacity|cursor|z-index|text-|list-|box-|align-|justify-)\b'
    if re.search(r'[^\s{]{1,200}[ \t]*\{', text) and \
       re.search(_CSS_PROPS, text) and \
       re.search(r':\s*[\w#"\'(]', text) and \
       re.search(r';\s*\}', text):
        return 'css'

    # Shell/Bash
    _SHELL_SHEBANG = r'^#!\s*/\S*(sh|bash|zsh|ksh|dash)\b'
    _SHELL_KEYWORDS = r'\b(fi|esac|elif|done)\b'
    _SHELL_CONSTRUCTS = r'(if\s+\[\[?|for\s+\w+\s+in\s+|while\s+\[\[?|case\s+\S+\s+in\b|\bdo\b)'
    if re.search(_SHELL_SHEBANG, text, M) or \
       (re.search(_SHELL_KEYWORDS, text) and re.search(_SHELL_CONSTRUCTS, text)):
        return 'shell'

    # Makefile - tab-indented recipes
    if re.search(r'^\w[\w.\-/ ]*:', text, M) and \
       re.search(r'^\t\S', text, M):
        return 'makefile'

    # VimScript - use function! (with !) to avoid matching PHP/JS/Lua `function`;
    # plain `set`/`let g:`/mapping commands are unambiguous on their own
    if re.search(r'^(set\s+\w|let\s+[gslbwt]:\w|function!\s+\w|syntax\s+(enable|on|off)|colorscheme\s+\w)', text, M) or \
       re.search(r'^(nnoremap|vnoremap|inoremap|xnoremap|noremap|map)\b', text, M):
        return 'vim'

    # Perl
    if re.search(r'\buse\s+strict\b|\buse\s+warnings\b', text) or \
       (re.search(r'\bsub\s+\w+\s*\{', text) and
        re.search(r'\b(my|local|our)\s+[\$@%]', text)):
        return 'perl'

    # YAML - key: value structure (last resort; many config formats look like YAML)
    if re.search(r'^---', text, M) or \
       (re.search(r'^\w[\w \t]*:\s+\S', text, M) and
        re.search(r'^\s+-\s+\S', text, M)):
        return 'yaml'

    return None


# MARKDOWN

# Never Markdown: other formats that embed or resemble it.
_MD_OTHER_FORMAT = re.compile(r'#!|<\?|<!doctype|<html|\{|\[\s*(["{]|$)|diff --git |--- \S', re.IGNORECASE)
# One such line outside a code fence means the text is source code.
_MD_CODE_LINE = re.compile(
    r'[rRuU]?(\"{3}|\'{3})|(def|class)\s+\w+\s*[(:]|from\s+[\w.]+\s+import\s|import\s+[\w.{*"\']+.*(;|["\'])$|import\s+[\w.]+$'
    r'|#include\s*[<"]|package\s+[\w.]+;?$|FROM\s+\S+$|@@ .* @@'
    r'|(export|const|let|var|function|public|private|static|using|fn|func|type|struct|impl)\s.*[;{(]$')
# Lines that are likely code or config. Prose has few of them.
_MD_CODE_LIKE = re.compile(
    r'.*([;{}]|\b(do|then|end|fi|done))$|[\w.$\[\]"\'-]+\s*(=|:=|\+=|<-)\s*\S|[\w.-]+:(\s+\S.*)?$'
    r'|\[[^\[\]]+\]$|(return|if|for|while|echo|sudo|export|set|RUN|COPY|ENV|CMD)\s')
_MD_YAML_ITEM = re.compile(r'\s*-\s+[\w.-]+:(\s|$)')
_MD_COMMENT = re.compile(r'\s*(//|/\*|--\s|;)')
# Only backticks: ~~~ also underlines headings in reStructuredText.
_MD_FENCE = re.compile(r' {0,3}(`{3,})([^`]*)$')
_MD_HEADING = re.compile(r'(#{1,6})\s+\S')
_MD_TABLE_RULE = re.compile(r'\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?$')
_MD_LINK = re.compile(r'(?<!\w)\[[^\[\]]+\]\((https?://|mailto:|[#/]|\.{1,2}/|[\w-]+\.\w)[^()\s]*\)')
_MD_BOLD = re.compile(r'(?<![\w*/])\*\*[\w"\'(`\[][^*]*\*\*(?![\w*/])')
_MD_CODE_SPAN = re.compile(r'(?<![`\w=$\\])`[^`]+`(?![`\w])')
_MD_LIST = re.compile(r' {0,3}([-*+]|\d{1,9}[.)])\s+\S')
_MD_TASK = re.compile(r'\s*[-*+]\s+\[[ xX]\]\s+\S')
_MD_QUOTE = re.compile(r' {0,3}>\s+\S')


def _is_markdown(text):
    """
    Return True if several independent signs say Markdown and little says code.

    The result only decides whether the paste page offers a rendered view. Users
    can also pick Markdown by hand, so the renderer in main.ts must be safe for
    any input and must never rely on this check. When in doubt, answer False.

    Patterns match one line at a time and the caller limits the text, so hostile
    input cannot make this slow.
    """
    if _MD_OTHER_FORMAT.match(text):
        return False
    lines = [line.rstrip() for line in text.splitlines()]

    # Front matter is YAML, so leave it out.
    if lines and lines[0] == '---' and '---' in lines[1:]:
        lines = lines[lines.index('---', 1) + 1:]

    # Code inside fences says nothing about the text around it.
    prose, fence, fences = [], None, 0
    for line in lines:
        match = _MD_FENCE.match(line)
        if fence:
            if match and match[1].startswith(fence) and not match[2].strip():
                fence = None
        elif match:
            fence = match[1]
            fences += 1
            prose.append('')
        else:
            prose.append(line)

    filled = [line for line in prose if line]
    if any(_MD_CODE_LINE.match(line) for line in filled):
        return False
    code_like = sum(bool(_MD_CODE_LIKE.match(line.lstrip())) for line in filled
                    if not _MD_LINK.search(line))
    if code_like > max(1, len(filled) * 0.25):
        return False

    # HEADINGS: a comment usually touches the code below it, a heading usually
    # has blank lines around it.
    padded = ['', *prose, '']
    headings = 0
    for before, line, after in zip(padded, padded[1:], padded[2:]):
        if _MD_HEADING.match(line):
            headings = max(headings, 1 if before or after else 2)

    # Emphasis and code spans also occur in comments, which are skipped here.
    body = [line for line in filled if not line.lstrip().startswith('#') and not _MD_COMMENT.match(line)]
    markup = 0
    if fences:
        markup += 3
    if any(_MD_TASK.match(line) for line in body):
        markup += 3
    if any('|' in a and '|' in b and _MD_TABLE_RULE.match(b) for a, b in zip(prose, prose[1:])):
        markup += 3
    # Changelogs link their version headings (##). A single # may be a comment.
    if any(_MD_LINK.search(line) for line in filled
           if line in body or line.startswith('##')):
        markup += 2
    if any(_MD_BOLD.search(line) for line in body):
        markup += 2
    if any(_MD_CODE_SPAN.search(line) for line in body):
        markup += 1
    if any(_MD_QUOTE.match(line) for line in body):
        markup += 1
    lists = sum(bool(_MD_LIST.match(line)) for line in body) >= 2

    # A heading and a list alone also describe a commented YAML file.
    if not markup and (code_like or any(_MD_YAML_ITEM.match(line) for line in filled)):
        return False
    return (headings == 2 or markup >= 2) and headings + markup + lists >= 3


def detect_language(content):
    if not content or len(content.strip()) < 10:
        return None
    text = content[:4000]

    # First: Markdown often holds code blocks that the checks below would match.
    if _is_markdown(text):
        return 'markdown'

    # Assembly files often open with large comment blocks (copyright headers,
    # test-case descriptions) that push directives past the 4000-char window.
    # Scan a wider slice specifically for assembly before running other checks.
    _ASM_DIR = r'^[ \t]*\.(section|text|data|bss|global|globl|macro|endm|align|balign|byte|word|long|quad|fill|skip|space|zero|equ|set|type|size|string|asciz|ascii)\b'
    extended = content[:16000]
    M = re.MULTILINE
    if re.search(_ASM_DIR, extended, M):
        if re.search(r'^[ \t]*\.(macro|endm)\b', extended, M) or \
           len(re.findall(_ASM_DIR, extended, M)) >= 2:
            return 'x86asm'

    # Manual patterns run first - they are more targeted and avoid Pygments
    # false positives (e.g. Pygments scores Apache config as XML).
    # Pygments covers languages with strong textual markers (shebangs, <?php, etc.)
    # that manual detection doesn't handle.
    return _manual_detect(text) or _pygments_detect(text)
