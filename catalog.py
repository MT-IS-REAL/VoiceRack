"""Read local FL entries and filenames only. No plug-in code runs during discovery."""
import os
import re
from pathlib import Path
from collections import defaultdict
from typing import NamedTuple

DATABASE = Path.home()/'Documents/Image-Line/FL Studio/Presets/Plugin database/Installed'
PATH = re.compile(rb'[A-Za-z]:\\[^\x00-\x1f]*?\.vst3', re.I)

class Item(NamedTuple):
    name: str
    vendor: str
    group: str
    path: str = ''

    @property
    def uid(self):
        return self.path.casefold() if self.path else 'builtin/'+self.name

def collect(root, builtins, database=DATABASE):
    root=Path(root)
    found=defaultdict(list)
    for folder, dirs, files in os.walk(root):
        for name in dirs+files:
            if name.lower().endswith('.vst3'):
                found[name.casefold()].append(Path(folder)/name)
        dirs[:]=[d for d in dirs if not d.lower().endswith('.vst3') and not os.path.isjunction(Path(folder)/d)]
    items=[Item(k,'VoiceRack','内置') for k in builtins]
    known=set()
    instruments=set()
    for kind in ('Effects','Generators'):
        for f in (database/kind/'VST3').rglob('*.fst'):
            try:
                data=f.read_bytes()
            except OSError:
                continue
            m=PATH.search(data)
            old=Path(m[0].decode('utf8','replace')) if m else None
            filename=(old.name if old else f.stem+'.vst3').casefold()
            if kind=='Generators':
                instruments.add(filename)
                continue
            choices=found.get(filename,[])
            if old and old.is_relative_to(root) and old.exists(): p=old
            elif len(choices)==1: p=choices[0]
            else: continue
            fields=re.findall(rb'[ -~]{3,}',data)
            vendor=fields[-1].decode() if fields else ''
            if not vendor or '\\' in vendor or len(vendor)>50: vendor=p.parent.name
            if p not in known:
                items.append(Item(f.stem,vendor,'FL 效果器',str(p)))
                known.add(p)
    for filename,paths in found.items():
        if filename in instruments: continue
        for p in paths:
            if p in known: continue
            parts=p.relative_to(root).parts
            vendor=parts[0] if len(parts)>1 and parts[0]!='Contents' else '未分类'
            items.append(Item(p.stem,vendor,'其他 VST3',str(p)))
    return items

def filtered(items,query,group,vendor,stars):
    terms=''.join(query.casefold().split())
    def match(i):
        if group=='★ 收藏':
            if i.uid not in stars: return False
        elif group!='全部' and i.group!=group: return False
        if vendor!='全部厂商' and vendor!=i.vendor: return False
        return terms in ''.join((i.vendor+i.name+Path(i.path).stem).casefold().split())
    return sorted(filter(match,items),key=lambda i:(i.uid not in stars,
        ('内置','FL 效果器','其他 VST3').index(i.group),i.name.casefold()))
