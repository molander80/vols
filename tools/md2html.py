"""Сборка HTML-версии руководства из Markdown (без внешних зависимостей).

Использование:
    python tools/md2html.py docs/Руководство_пользователя.md docs/Руководство_пользователя.html

Поддерживается используемое в руководстве подмножество Markdown: заголовки,
абзацы, списки, таблицы, блоки кода, цитаты, горизонтальные линии, ссылки,
**жирный**, *курсив* и `код`. HTML затем можно открыть в Word и сохранить как DOCX.
"""

import html
import re
import sys


def inline(text):
    text = html.escape(text, quote=False)
    text = re.sub(r'`([^`]+)`', lambda m: f'<code>{m.group(1)}</code>', text)
    text = re.sub(r'\*\*([^*]+)\*\*', r'<strong>\1</strong>', text)
    text = re.sub(r'(?<!\*)\*([^*]+)\*(?!\*)', r'<em>\1</em>', text)
    text = re.sub(r'\[([^\]]+)\]\(([^)]+)\)', r'<a href="\2">\1</a>', text)
    return text


def is_table_sep(line):
    s = line.strip()
    return bool(re.match(r'^\|?[\s:|-]+\|?$', s)) and '-' in s and '|' in s


def split_row(line):
    s = line.strip()
    if s.startswith('|'):
        s = s[1:]
    if s.endswith('|'):
        s = s[:-1]
    return [c.strip() for c in s.split('|')]


def convert(md):
    lines = md.replace('\r\n', '\n').split('\n')
    out = []
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if stripped.startswith('```'):
            i += 1
            buf = []
            while i < n and not lines[i].strip().startswith('```'):
                buf.append(lines[i])
                i += 1
            i += 1
            out.append('<pre><code>' + html.escape('\n'.join(buf)) + '</code></pre>')
            continue

        if not stripped:
            i += 1
            continue

        m = re.match(r'^(#{1,6})\s+(.*)$', stripped)
        if m:
            level = len(m.group(1))
            out.append(f'<h{level}>{inline(m.group(2))}</h{level}>')
            i += 1
            continue

        if re.match(r'^---+$', stripped):
            out.append('<hr>')
            i += 1
            continue

        if stripped.startswith('|') and i + 1 < n and is_table_sep(lines[i + 1]):
            header = split_row(stripped)
            i += 2
            rows = []
            while i < n and lines[i].strip().startswith('|'):
                rows.append(split_row(lines[i]))
                i += 1
            out.append('<table>')
            out.append('<thead><tr>' + ''.join(
                f'<th>{inline(c)}</th>' for c in header) + '</tr></thead>')
            out.append('<tbody>')
            for row in rows:
                out.append('<tr>' + ''.join(
                    f'<td>{inline(c)}</td>' for c in row) + '</tr>')
            out.append('</tbody></table>')
            continue

        if re.match(r'^\s*[-*]\s+', line):
            items = []
            while i < n and re.match(r'^\s*[-*]\s+', lines[i]):
                items.append(re.sub(r'^\s*[-*]\s+', '', lines[i]))
                i += 1
            out.append('<ul>' + ''.join(f'<li>{inline(x)}</li>' for x in items) + '</ul>')
            continue

        if re.match(r'^\s*\d+\.\s+', line):
            items = []
            while i < n and re.match(r'^\s*\d+\.\s+', lines[i]):
                items.append(re.sub(r'^\s*\d+\.\s+', '', lines[i]))
                i += 1
            out.append('<ol>' + ''.join(f'<li>{inline(x)}</li>' for x in items) + '</ol>')
            continue

        if stripped.startswith('>'):
            items = []
            while i < n and lines[i].strip().startswith('>'):
                items.append(re.sub(r'^\s*>\s?', '', lines[i]))
                i += 1
            out.append('<blockquote>' + '<br>'.join(inline(x) for x in items) + '</blockquote>')
            continue

        buf = [stripped]
        i += 1
        while i < n:
            nxt = lines[i]
            if not nxt.strip():
                break
            if re.match(r'^(#{1,6})\s+', nxt.strip()):
                break
            if nxt.strip().startswith('```') or nxt.strip().startswith('|'):
                break
            if re.match(r'^\s*[-*]\s+', nxt) or re.match(r'^\s*\d+\.\s+', nxt):
                break
            buf.append(nxt.strip())
            i += 1
        out.append('<p>' + inline(' '.join(buf)) + '</p>')

    return '\n'.join(out)


TEMPLATE = """<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<title>VOLS - Руководство пользователя</title>
<style>
  @page { size: A4; margin: 18mm 16mm 18mm 18mm; }
  body { font-family: "Segoe UI", Calibri, Arial, sans-serif; font-size: 10.5pt;
         color: #1f2937; line-height: 1.45; }
  h1 { font-size: 22pt; color: #0f172a; margin: 0 0 6pt 0; }
  h2 { font-size: 15pt; color: #0b4f8a; margin: 18pt 0 6pt 0;
       border-bottom: 1px solid #cbd5e1; padding-bottom: 2pt; }
  h3 { font-size: 12.5pt; color: #0f172a; margin: 12pt 0 4pt 0; }
  h4 { font-size: 11pt; color: #334155; margin: 10pt 0 3pt 0; }
  p { margin: 3pt 0 6pt 0; text-align: justify; }
  ul, ol { margin: 3pt 0 6pt 18pt; padding: 0; }
  li { margin: 2pt 0; }
  table { border-collapse: collapse; width: 100%; margin: 6pt 0 10pt 0; }
  th, td { border: 1px solid #94a3b8; padding: 3pt 5pt; vertical-align: top;
           font-size: 9.5pt; text-align: left; }
  th { background: #e2e8f0; font-weight: 600; }
  code { font-family: Consolas, "Courier New", monospace; font-size: 9.5pt;
         background: #f1f5f9; padding: 0 2pt; }
  pre { background: #f8fafc; border: 1px solid #cbd5e1; padding: 6pt;
        font-family: Consolas, monospace; font-size: 9pt; white-space: pre-wrap; }
  blockquote { margin: 6pt 0; padding: 4pt 8pt; border-left: 3px solid #2563eb;
               background: #eff6ff; }
  hr { border: none; border-top: 1px solid #cbd5e1; margin: 12pt 0; }
  a { color: #1d4ed8; text-decoration: none; }
</style>
</head>
<body>
__BODY__
</body>
</html>
"""


def main():
    if len(sys.argv) != 3:
        print('usage: md2html.py <input.md> <output.html>')
        sys.exit(2)
    src, dst = sys.argv[1], sys.argv[2]
    with open(src, encoding='utf-8') as f:
        md = f.read()
    body = convert(md)
    with open(dst, 'w', encoding='utf-8') as f:
        f.write(TEMPLATE.replace('__BODY__', body))
    print(f'HTML: {dst} ({len(body)} символов)')


if __name__ == '__main__':
    main()
