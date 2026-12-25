import time

import pytest

from app.langdetect import detect_language

MARKDOWN = {
    'heading and link': '# Render test\n\nA [test link](https://example.com/) and https://example.org/ plain.',
    'heading and emphasis': '# Title\n\nSome **bold** text.',
    'heading and code span': '# Title\n\nRun `make` first.',
    'windows line endings': '# Title\r\n\r\nSome **bold** text.\r\n',
    'heading and list': '# Shopping\n\n- milk\n- eggs\n',
    'fence only': 'Run this:\n\n```bash\nfor x in *; do echo "$x"; done\n```\n\nThen wait.',
    'sql in a fence': '# Query\n\n```sql\nSELECT * FROM users;\n```\n',
    'python in a fence': '## Usage\n\n```python\nclass A:\n    def f(self):\n        pass\n```\n',
    'dockerfile in a fence': '# Image\n\n```dockerfile\nFROM alpine\nRUN true\n```\n',
    'assembly in a fence': '# Boot\n\n```asm\n.section .text\n.globl _start\n```\n',
    'unclosed fence': '# Log\n\nOutput:\n\n```\nimport os\n' + 'x = 1;\n' * 50,
    'table': 'Results so far\n\n| a | b |\n|---|:-:|\n| 1 | 2 |\n',
    'task list': '- [x] write\n- [ ] review\n',
    'front matter': '---\ntitle: Hello\ntags: [a, b]\n---\n\n# Hello\n\nSome **bold** text.',
    'changelog': '# Changelog\n\n## [1.0.1](https://example.com/c)\n\n- fix: one\n- fix: two\n',
}

NOT_MARKDOWN = {
    'python comments': '# Load `config` and **merge** it\nimport os\n\nprint(os.environ)\n',
    'python docstring': '"""\n# Title\n\nSome **bold** text and `code`.\n"""\nfrom a import b\n',
    'python with an underlined docstring': '# a/b.py\n#\n\nx\n\n~~~\n\nfrom _ast import Add\n',
    'weak signs only': '# 3 DIGIT\n- MINUS\n* STAR\n> GREATER\n',
    'python with a multi-line def': '# Usage\n\ndef f(a,\n      b):\n    """See [x](https://a.b) and **b**"""\n',
    'shell comments': '# Install `foo`\napt-get install foo\n\n# Run **it**\nfoo --now\n',
    'ruby with a linked comment': '# Frob\n\n# See [docs](https://a.b)\nrequire "x"\nputs "hi"\nputs "yo"\n',
    'shell script': '#!/bin/sh\n# Title\n\n# See [docs](https://example.com)\necho "**hi**"\n',
    'shell substitution': '# Stamp\n\nNOW=`date`\nUSERS=`who`\n',
    'yaml': '# Settings for `app`\n\nname: x\nitems:\n  - a\n  - b\n',
    'yaml with indented comments': '# Settings for the service\n\nserver:\n  # See [the docs](https://example.com/docs) for the options\n'
        + '  # more\n' * 5 + '  port: 80\n',
    'yaml list': '# Hosts\n\nhosts:\n- a\n- b\n',
    'ini': '# Use **care**\n\n[server]\nport = 80\nhost = `x`\n',
    'dockerfile': '# Build `app`\n\nFROM alpine\nRUN apk add curl\n',
    'javascript': '// See [docs](https://example.com) and **this**\nconst a = `x`;\nconst b = `y`;\n',
    'c': '# comment\n\n#include <stdio.h>\nint main() { return 0; }\n',
    'html': '<!DOCTYPE html>\n<p>**a** [b](https://example.com) `c`</p>\n',
    'php': '<?php\n# Title\n\necho "**a** [b](https://example.com)";\n',
    'diff': 'diff --git a/x.md b/x.md\n@@ -1 +1 @@\n- **a** [b](https://example.com)\n+ `c`\n',
    'globs': '# Ignore\n\n**/node_modules/**\n**/dist/**\n',
    'indexing': 'x = a[i](b.c)\ny = a[j](b.d)\n',
    'prose': 'Just a sentence about nothing.\n\nAnd another one.',
    'json': '{"a": "# T **b** [c](https://example.com)"}',
}


@pytest.mark.parametrize('text', MARKDOWN.values(), ids=MARKDOWN)
def test_detects_markdown(text):
    assert detect_language(text) == 'markdown'


@pytest.mark.parametrize('text', NOT_MARKDOWN.values(), ids=NOT_MARKDOWN)
def test_does_not_mistake_other_text_for_markdown(text):
    assert detect_language(text) != 'markdown'


@pytest.mark.parametrize('unit', [
    '[', '](', '[a](', '**a', '*', '`', '`a', '|', '|---', '-', '---|', ':', ' ', '\t', '#', '# ', '> ', '- [',
    'a.', 'import a', 'def a', '-  ', '1', '~~~', '```\n', '# a\n', '[a](a.', '\u2028', '\x00',
])
def test_hostile_input_is_cheap(unit):
    start = time.perf_counter()
    detect_language('# a\n\n' + unit * 100_000)
    detect_language(unit * 4000 + '!')
    assert time.perf_counter() - start < 2
