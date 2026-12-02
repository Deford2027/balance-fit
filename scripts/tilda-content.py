#!/usr/bin/env python3
"""Выгрузка контента страниц из снимка Тильды: src/data/pages/*.json -> src/data/content/*.json.

Запускается после scripts/tilda-port.mjs (npm run port). Страницы в новом дизайне собираются
из этих файлов общим шаблоном (src/components/pages/ContentPage.astro, src/lib/blocks.ts),
поэтому формат записей менять нельзя:

    {path, title, description, recs: [{id, type, img, texts[], btns[], form, html[],
                                       iframes[], embed, table{head,rows}, tabs[], columns{}}]}

Разбор по типам блоков Тильды: 396 – Zero-блок (тексты, фото, кнопки, формы), 431 – таблица цен,
248/106/121/794/795 – текстовый блок (html как есть), 131 – встраивание, 395 – вкладки.
В Zero-блоке порядок текстов на экране задаётся координатами из <style> (.tn-elem__NNN{top;left}),
а не порядком в разметке, поэтому тексты и кнопки сортируются по этим координатам.
"""
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGES = ROOT / 'src/data/pages'
OUT = ROOT / 'src/data/content'

TEXT_TYPES = {'248', '106', '121', '794', '795'}
VOID = {'br', 'img', 'input', 'meta', 'link', 'source', 'hr', 'col', 'use', 'path'}
# служебные блоки Тильды – шапка, меню, попапы, подвал, кнопка «наверх»: их заменяет каркас сайта
SERVICE = re.compile(r'uc-(top-menu|burger|popup|footer|contact-block|menu-select|to-the-top)')
# 390 – блок-попап Тильды (t-popup): его содержимое выводится только в модалке, не на странице
SKIP_TYPES = {'390', '450', '702', '886', '890'}


class Node:
    __slots__ = ('tag', 'attrs', 'kids', 'parent')

    def __init__(self, tag, attrs=None, parent=None):
        self.tag = tag
        self.attrs = attrs or {}
        self.kids = []
        self.parent = parent

    def cls(self):
        return self.attrs.get('class', '')

    def walk(self):
        for k in self.kids:
            if isinstance(k, Node):
                yield k
                yield from k.walk()

    def text(self):
        out = []
        for k in self.kids:
            if isinstance(k, str):
                out.append(k)
            elif k.tag == 'br':
                out.append('<br>')
            else:
                out.append(k.text())
        return re.sub(r'\s+', ' ', ''.join(out)).strip()

    def html(self):
        out = []
        for k in self.kids:
            if isinstance(k, str):
                out.append(k)
            elif k.tag in VOID:
                out.append(f'<{k.tag}>' if k.tag == 'br' else '')
            else:
                inner = k.html()
                if k.tag in ('b', 'strong', 'i', 'em', 'u', 'span', 'a', 'p', 'ul', 'ol', 'li', 'h2', 'h3', 'h4'):
                    att = f' href="{k.attrs["href"]}"' if k.tag == 'a' and k.attrs.get('href') else ''
                    out.append(f'<{k.tag}{att}>{inner}</{k.tag}>')
                else:
                    out.append(inner)
        return re.sub(r'\s+', ' ', ''.join(out)).strip()


class Tree(HTMLParser):
    """Дерево разметки; <script> и <style> не разбираем – их содержимое берём строкой."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node('root')
        self.cur = self.root
        self.styles = []
        self.skip = None

    def handle_starttag(self, tag, attrs):
        if self.skip:
            return
        a = {k: (v or '') for k, v in attrs}
        if tag in ('script', 'style'):
            self.skip = tag
            return
        node = Node(tag, a, self.cur)
        self.cur.kids.append(node)
        if tag not in VOID:
            self.cur = node

    def handle_startendtag(self, tag, attrs):
        if self.skip:
            return
        self.cur.kids.append(Node(tag, {k: (v or '') for k, v in attrs}, self.cur))

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip:
                self.skip = None
            return
        node = self.cur
        while node is not self.root and node.tag != tag:
            node = node.parent
        if node is not self.root:
            self.cur = node.parent

    def handle_data(self, data):
        if self.skip == 'style':
            self.styles.append(data)
        elif not self.skip and data.strip():
            self.cur.kids.append(data)


def coords(styles):
    """Координаты элементов Zero-блока: .tn-elem__NNN{...top:12px;left:34px}"""
    pos = {}
    for css in styles:
        for sel, body in re.findall(r'([^{}]+)\{([^{}]*)\}', css):
            m = re.search(r'tn-elem__(\w+)', sel)
            if not m or '@media' in sel:
                continue
            top = re.search(r'top:\s*(-?[\d.]+)px', body)
            left = re.search(r'left:\s*(-?[\d.]+)px', body)
            if top or left:
                prev = pos.get(m.group(1))
                val = (float(top.group(1)) if top else (prev[0] if prev else 0.0),
                       float(left.group(1)) if left else (prev[1] if prev else 0.0))
                pos[m.group(1)] = val
    return pos


def elem_key(node, pos):
    """Положение элемента на экране – для порядка текстов и кнопок. Координаты Zero-блока лежат
       в атрибутах самого элемента (data-field-top-value/left), в стилях их нет."""
    n = node
    while n is not None:
        top, left = n.attrs.get('data-field-top-value'), n.attrs.get('data-field-left-value')
        if top is not None:
            try:
                return (float(top), float(left or 0))
            except ValueError:
                pass
        m = re.search(r'tn-elem__(\w+)', n.cls())
        if m and m.group(1) in pos:
            return pos[m.group(1)]
        n = n.parent
    return (1e9, 1e9)


def img_of(rec):
    for n in rec.walk():
        src = n.attrs.get('data-original') or n.attrs.get('data-content-cover-bg')
        if src and 'tn-atom' in n.cls() and not src.endswith('.svg'):
            return src
        if n.tag == 'img' and n.attrs.get('data-original') and 'tn-atom__img' in n.cls():
            return n.attrs['data-original']
    return None


def in_link(node):
    n = node.parent
    while n is not None:
        if n.tag == 'a':
            return True
        n = n.parent
    return False


def zero(rec, pos):
    """Zero-блок (396): тексты, кнопки, фото, форма."""
    texts, btns = [], []
    for n in rec.walk():
        if 'tn-atom' not in n.cls():
            continue
        if n.tag == 'a':
            label = n.text()
            href = n.attrs.get('href', '')
            if label and href:
                btns.append((elem_key(n, pos), {'text': label, 'href': href}))
            continue
        if in_link(n):
            continue  # подпись кнопки – уже учтена в btns
        if n.attrs.get('field', '').startswith('tn_text') or (n.tag == 'div' and n.text() and not n.attrs.get('data-original')):
            html = n.html()
            if html:
                texts.append((elem_key(n, pos), html))
    texts.sort(key=lambda x: x[0])
    btns.sort(key=lambda x: x[0])
    seen, out_t = set(), []
    for _, t in texts:
        if t not in seen:
            seen.add(t)
            out_t.append(t)
    seen, out_b = set(), []
    for _, b in btns:
        if b['href'] not in seen:
            seen.add(b['href'])
            out_b.append(b)
    return out_t, out_b


def table_of(rec):
    rows = [[c.html() for c in tr.kids if isinstance(c, Node) and c.tag in ('td', 'th')]
            for tr in rec.walk() if tr.tag == 'tr']
    rows = [r for r in rows if r]
    return {'head': rows[0], 'rows': rows[1:]} if len(rows) > 1 else None


def tabs_of(rec):
    """Вкладки (395): li.t395__tab с подписью и номерами записей, которые вкладка показывает."""
    out = []
    for n in rec.walk():
        if 't395__tab' not in n.cls():
            continue
        title = n.text()
        ids = [i for i in (n.attrs.get('data-tab-rec-ids') or '').split(',') if i]
        if title:
            out.append({'title': title, 'recs': ['rec' + i for i in ids]})
    return out or None


def record(node, styles):
    rid = node.attrs.get('id', '')
    rtype = node.attrs.get('data-record-type', '')
    rec = {'id': rid, 'type': rtype, 'img': None, 'texts': [], 'btns': []}
    if rtype == '396':
        pos = coords(styles)
        rec['texts'], rec['btns'] = zero(node, pos)
        rec['img'] = img_of(node)
        if any(n.tag == 'form' for n in node.walk()):
            rec['form'] = True
    elif rtype == '431':
        t = table_of(node)
        if not t:
            return None
        rec['table'] = t
    elif rtype in TEXT_TYPES:
        html = [n.html() for n in node.walk() if 't-text' in n.cls() or 't-redactor' in n.cls()]
        html = [h for h in html if h]
        if not html:
            return None
        rec['html'] = html[:1]
    elif rtype == '131':
        frames = [n.attrs.get('src', '') for n in node.walk() if n.tag == 'iframe']
        if frames:
            rec['iframes'] = frames
            rec['type'] = 'doc'
        else:
            return None
    elif rtype == '395':
        t = tabs_of(node)
        if not t:
            return None
        rec['tabs'] = t
    elif rtype == '390':
        # блок-карточка (например «Программа лояльности» на акциях): заголовок, текст, кнопки
        texts = [n.html() for n in node.walk()
                 if re.search(r't-card__title|t-card__descr|t-title|t-descr|t-text', n.cls()) and n.text()]
        btns = [{'text': n.text(), 'href': n.attrs.get('href', '')}
                for n in node.walk() if n.tag == 'a' and 't-btn' in n.cls() and n.text()]
        if not texts:
            return None
        rec['texts'], rec['btns'] = texts, btns
        rec['img'] = img_of(node)
        rec['type'] = '396'  # собирается теми же блоками нового дизайна
    else:
        return None
    if not any(rec.get(k) for k in ('texts', 'btns', 'img', 'table', 'html', 'iframes', 'tabs')):
        return None
    return rec


def page(data):
    body = data.get('body') or ''
    tree = Tree()
    tree.feed(body)
    recs = []
    for node in tree.root.walk():
        if 't-rec' in node.cls() and node.attrs.get('data-record-type') not in (None, *SKIP_TYPES) and not SERVICE.search(node.cls()):
            start = body.find('id="%s"' % node.attrs.get('id', '\0'))
            end = body.find('<div id="rec', start + 10)
            style = re.findall(r'<style[^>]*>(.*?)</style>', body[start:end if end > 0 else None], re.S)
            r = record(node, style)
            if r:
                recs.append(r)
    head = data.get('head') or ''
    title = re.search(r'<title>(.*?)</title>', head, re.S)
    desc = re.search(r'<meta name="description" content="(.*?)"', head, re.S)
    return {
        'path': data['path'],
        'title': title.group(1).strip() if title else data['path'],
        'description': desc.group(1).strip() if desc else None,
        'recs': recs,
    }


def main(argv):
    only = argv[1:] if len(argv) > 1 else None
    OUT.mkdir(parents=True, exist_ok=True)
    made = 0
    for f in sorted(PAGES.glob('*.json')):
        data = json.loads(f.read_text(encoding='utf-8'))
        if data.get('redirect') or not data.get('body'):
            continue
        if only and data['path'] not in only:
            continue
        out = page(data)
        if not out['recs']:
            continue
        name = (data['path'] or 'index').replace('/', '__') + '.json'
        (OUT / name).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8')
        made += 1
    print(f'страниц контента: {made}')


if __name__ == '__main__':
    main(sys.argv)
