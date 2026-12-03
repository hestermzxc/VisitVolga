"""План исправления ключей импорта из конкретной выгрузки."""
import collections
import json
from itertools import chain
from pathlib import Path


def build(rows, reserved=()):
    owners = collections.defaultdict(list)
    for row in rows:
        owners[row['IE_XML_ID']].append(row['IE_ID'])
    occupied = {value.casefold() for value in chain(owners, reserved)}
    groups = []
    for old, ids in sorted(owners.items()):
        if len(ids) == 1 and old:
            continue
        ids.sort(key=lambda eid: (eid != old, int(eid)))
        members = []
        for i, eid in enumerate(ids):
            target = old
            if i or not old:
                target = eid
                suffix = 1
                while target.casefold() in occupied:
                    target = f'vv-{eid}' if suffix == 1 else f'vv-{eid}-{suffix}'
                    suffix += 1
                occupied.add(target.casefold())
            members.append({'id': eid, 'target': target})
        groups.append({'old': old, 'members': members})
    return groups


def write_script(groups, folder):
    template = Path(__file__).with_name('fix_xml_id.php').read_text(encoding='utf-8')
    data = '[\n' + ',\n'.join(json.dumps(group, ensure_ascii=False) for group in groups) + '\n]'
    marker = "\n[]\nVISITVOLGA_PLAN;"
    if template.count(marker) != 1:
        raise ValueError('В шаблоне PHP отсутствует место для плана XML_ID.')
    script = template.replace(marker, f"\n{data}\nVISITVOLGA_PLAN;")
    (Path(folder) / 'fix_xml_id.php').write_text(script, encoding='utf-8')
