"""Throwaway V4 prototype: split a chunk into structural units (D1/D1a/D1c shapes)."""
import re

NUM_HEAD = re.compile(r'^#+\s*(?:(?:Section|Clause|Part|Article|Schedule|Annex|Appendix|Paragraph)\s+)?\d+(?:\.\d+)*[.)]?\s+\S')
ITEM = re.compile(r'^(\d+(?:\.\d+)*[.)]?|[-*+]|\([a-z0-9]+\)|[a-z][.)])\s+')
BOLD_ITEM = re.compile(r'^(?:\d+(?:\.\d+)*[.)]?|[-*+]|\([a-z0-9]+\)|[a-z][.)])\s+\*\*([^*]{2,80}?)\*\*')
BOLD_PARA = re.compile(r'^\*\*([^*]{2,80}?)\*\*')
PLAIN_NUM = re.compile(r'^\d+(?:\.\d+){1,3}\.?\s+\S')
SEP = re.compile(r'^\|[\s\-:|]+\|$')
CAP = 700


def _cells(t):
    return [c.strip() for c in t.strip().strip('|').split('|')]


def _clean(s):
    return re.sub(r'\s+', ' ', re.sub(r'[*`#]', '', s)).strip()


def _lead(s, n=8):
    s = _clean(ITEM.sub('', s))
    s = re.sub(r'^\[[ xX]?\]\s*', '', s)
    m = re.split(r'\s[—–-]\s|:\s', s, maxsplit=1)
    head = m[0] if len(m) > 1 and len(m[0].split()) <= 10 else ' '.join(s.split()[:n])
    return head.strip(' .:')


def split_units(text):
    raw = [l.rstrip() for l in (text or '').splitlines()]
    lines = [l.strip() for l in raw if l.strip() and l.strip() not in ('---', '***')]
    units, cur_section, header = [], None, None
    list_parent = None  # index of the named-list unit the following items belong to

    def add(shape, name, body, member_of=None):
        units.append({'shape': shape, 'name': name, 'text': body[:CAP], 'member_of': member_of})
        return len(units) - 1

    i = 0
    while i < len(lines):
        t = lines[i]
        nxt = lines[i + 1] if i + 1 < len(lines) else ''
        if t.startswith('#'):
            header, list_parent = None, None
            title = _clean(t)
            if ITEM.match(nxt) and not nxt.startswith('|'):
                cur_section = None
                list_parent = add('named_list', title, title)
            else:
                cur_section = add('numbered_heading' if NUM_HEAD.match(t) else 'heading', title, title)
        elif t.startswith('|'):
            list_parent = None
            if SEP.match(t):
                pass
            elif SEP.match(nxt):
                header = _cells(t)
            else:
                cells = _cells(t)
                if header and len(header) == len(cells):
                    body = '; '.join(f'{h}: {c}' for h, c in zip(header, cells) if c)
                else:
                    body = ' | '.join(cells)
                add('table_row', _clean(cells[0]) if cells else '', _clean(body))
        elif ITEM.match(t):
            header = None
            m = BOLD_ITEM.match(t)
            shape = 'bold_item' if m else 'item'
            name = _clean(m.group(1)).strip(' .:') if m else _lead(t)
            add(shape, name, _clean(t), list_parent)
        elif t.endswith(':') and ITEM.match(nxt):
            header = None
            list_parent = add('named_list', _clean(t).rstrip(':'), _clean(t))
        elif BOLD_PARA.match(t) and len(_clean(t)) <= len(_clean(BOLD_PARA.match(t).group(1))) + 3:
            header, list_parent = None, None
            title = _clean(t).strip(' .:')
            if ITEM.match(nxt):
                cur_section = None
                list_parent = add('named_list', title, title)
            else:
                cur_section = add('bold_heading', title, title)
        elif BOLD_PARA.match(t) and len(_clean(t)) > len(_clean(BOLD_PARA.match(t).group(1))) + 3:
            header, list_parent = None, None
            add('bold_para', _clean(BOLD_PARA.match(t).group(1)).strip(' .:'), _clean(t))
        elif PLAIN_NUM.match(t):
            header, list_parent = None, None
            add('plain_numbered', _lead(t), _clean(t))
        else:
            # prose: joins its section's heading unit (or the named list it follows)
            header = None
            tgt = cur_section if list_parent is None else None
            if tgt is not None and len(units[tgt]['text']) < CAP:
                units[tgt]['text'] = (units[tgt]['text'] + ' ' + _clean(t))[:CAP]
            list_parent = None
        i += 1
    # named list body: lead-in + its members
    for k, u in enumerate(units):
        if u['shape'] == 'named_list':
            mem = [x['text'] for x in units if x['member_of'] == k]
            u['n_members'] = len(mem)
            u['text'] = (u['text'] + ' ' + ' ; '.join(mem))[:CAP]
    return units
