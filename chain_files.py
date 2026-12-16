"""VoiceRack single-chain files and a read-only FL mixer state importer."""
import base64
import json
import os
import re
import struct
import tempfile
import uuid
from pathlib import Path, PureWindowsPath
from collections import defaultdict

FL_DIR = Path.home()/'Documents/Image-Line/FL Studio/Presets/Mixer presets'
LIMIT = 64*1024*1024
FORMAT = 'VoiceRack.Chain'


def class_id(fx):
    header = fx.preset_data[:40]
    if header[:4] != b'VST3' or not re.fullmatch(b'[a-fA-F0-9]{32}',header[8:]):
        raise ValueError('无法识别 VST3 插件标识')
    return header[8:].decode('ascii').upper()


def export_chain(path, slots, gains):
    # Keep devices, shortcuts and absolute installation paths local.
    path = Path(path)
    if path.suffix.lower() != '.vrack':
        raise ValueError('请使用 .vrack 文件名')
    entries = []
    for slot in slots:
        item = slot.dump() if slot else None
        if slot and slot.path:
            item['file'] = Path(item.pop('path')).name
            item['uid'] = class_id(slot.fx)
        entries.append(item)
    data = dict(format=FORMAT, version=1, slots=entries, gains=gains)
    blob = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2).encode('utf8')
    if len(blob)>LIMIT:
        raise ValueError('效果链超过 64 MB，请减少大型插件')
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, delete_on_close=False) as tmp:
        tmp_path=Path(tmp.name)
        try:
            tmp.write(blob)
            tmp.close()
            os.replace(tmp_path,path)
        finally:
            tmp_path.unlink(missing_ok=True)


def number(v, lo, hi):
    if type(v) not in (int,float) or not lo-1e-5 <= v <= hi+1e-5:
        raise ValueError('预设参数超出范围')
    return max(lo,min(hi,v))


def read_json(blob, fx, legacy):
    data=json.loads(blob.decode('utf-8-sig'))
    if not isinstance(data,dict) or not isinstance(data.get('slots'),list) or len(data['slots'])!=10:
        raise ValueError('请选择单条效果链文件，不支持整个快捷预设库')
    if not legacy and (data.get('format')!=FORMAT or data.get('version')!=1):
        raise ValueError('无法识别此 VoiceRack 文件版本')
    gains=data.get('gains')
    if not isinstance(gains,list) or len(gains)!=2:
        raise ValueError('预设缺少输入或输出增益')
    entries=[]
    for slot in data['slots']:
        if slot is None:
            entries.append(None)
            continue
        if not isinstance(slot,dict) or type(slot.get('on'))!=bool:
            raise ValueError('无效的插槽设置')
        key=slot['key']
        item=dict(key=key, on=slot['on'], wet=number(slot['wet'],0,100))
        if key=='VST3':
            filename=PureWindowsPath(slot['path'] if legacy else slot['file']).name
            name=slot['name']
            if not filename.lower().endswith('.vst3') or not isinstance(name,str) or not name or len(name)>512:
                raise ValueError('无效的插件名')
            uid=slot.get('uid','')
            if not legacy and not re.fullmatch('[0-9A-F]{32}',uid):
                raise ValueError('无效的插件标识')
            state=base64.b64decode(slot['state'],validate=True)
            if (state[:4]!=b'VC2!' or int.from_bytes(state[4:8],'little')!=len(state)-9
                    or b'<VST3PluginState' not in state[:256]):
                raise ValueError('无法识别插件状态 '+name)
            item.update(file=filename, name=name, state=state, uid=uid)
        elif key in fx:
            fields=fx[key][1:]
            params=slot['params']
            item['params']={n:number(params[n],lo,hi) for n,_,lo,hi,*_ in fields}
        else:
            raise ValueError('未知内置效果器 '+str(key))
        entries.append(item)
    return entries,[number(g,-24,24) for g in gains]


def events(blob):
    if (blob[:10]!=b'FLhd\x06\0\0\0\x40\0' or blob[14:18]!=b'FLdt'
            or len(blob)!=22+int.from_bytes(blob[18:22],'little')):
        raise ValueError('请选择 FL 混音器的 Save mixer track state 文件，单插件预设不适用')
    pos=22
    while pos<len(blob):
        kind=blob[pos]
        pos+=1
        if kind<192:
            size=1<<(kind//64)
        else:
            size=0
            for shift in range(0,35,7):
                v=blob[pos]
                pos+=1
                size|=(v&127)<<shift
                if v<128: break
            else: raise ValueError('FL 事件长度无效')
        if pos+size>len(blob):
            raise ValueError('FL 预设数据不完整')
        yield kind,blob[pos:pos+size]
        pos+=size


def chunks(buf):
    # Fruity Wrapper and its nested VST3 state use tagged, length-prefixed fields.
    pos=4
    fields={}
    while pos<len(buf):
        tag,size=struct.unpack_from('<IQ',buf,pos)
        pos+=12
        if pos+size>len(buf) or tag in fields:
            raise ValueError('不支持的 FL 插件数据')
        fields[tag]=buf[pos:pos+size]
        pos+=size
    return fields


def read_wrapper(payload):
    fields=chunks(payload)
    name=fields.get(54,b'VST').rstrip(b'\0').decode('utf8','replace')
    filename=PureWindowsPath(fields.get(55,b'').rstrip(b'\0').decode('utf8','replace')).name
    if filename.lower().endswith('.dll'):
        return dict(key=name, issue='VST2 暂不支持')
    if not filename.lower().endswith('.vst3') or len(fields.get(52,b''))!=16:
        return dict(key=name,issue='不支持的插件格式')
    uid=uuid.UUID(bytes_le=fields[52]).hex.upper()
    state=chunks(fields[53])
    comp,cont=state[3],state.get(2,b'')
    if not comp: raise ValueError('空的组件状态')
    # Rebuild a standard VST3 preset with the component and optional controller.
    header=struct.pack('<4sI32sQ',b'VST3',1,uid.encode(),48+len(comp)+len(cont))
    table=struct.pack('<4sI4sQQ4sQQ',b'List',2,b'Comp',48,len(comp),b'Cont',48+len(comp),len(cont))
    return dict(key='VST3',name=name,file=filename,uid=uid,flpreset=header+comp+cont+table)


def read_fl(blob):
    result=[None]*10
    seen=set()
    mix={}
    name=''
    payload=None
    for kind,value in events(blob):
        if kind==201:
            name=value.decode('utf-16le').rstrip('\0')
        elif kind==213:
            payload=value
        elif kind==98:
            idx=int.from_bytes(value,'little')
            if idx>=10 or idx in seen: raise ValueError('无法识别混音器插槽顺序')
            seen.add(idx)
            if name.casefold()=='fruity wrapper':
                try:
                    result[idx]=read_wrapper(payload or b'')
                except (KeyError,ValueError,struct.error):
                    result[idx]=dict(key='Fruity Wrapper',issue='未识别的插件状态')
            elif name or payload:
                result[idx]=dict(key=name or '未知插件',issue='FL 原生效果暂不支持')
            name,payload='',None
        elif kind==225:
            for _,control,_,address,val in struct.iter_unpack('<IBBHi',value):
                if control in (0,1): mix[address&63,control]=val
    if len(seen)!=10 or not any(result):
        raise ValueError('未找到完整的 FL 混音器效果链')
    for i,item in enumerate(result):
        if item:
            item.update(on=bool(mix.get((i,0),1)),wet=round(max(0,min(12800,mix.get((i,1),12800)))/128))
    return result,[0,0]


def read_chain(path, fx):
    path=Path(path)
    if path.suffix.lower() not in ('.fst','.vrack','.json'):
        raise ValueError('支持 .vrack、.fst 和旧版 .json 效果链')
    with path.open('rb') as f:
        blob=f.read(LIMIT+1)
    if len(blob)>LIMIT: raise ValueError('文件超过 64 MB')
    try:
        if path.suffix.lower()=='.fst': return read_fl(blob)
        return read_json(blob,fx,path.suffix.lower()=='.json')
    except (IndexError,KeyError,TypeError,struct.error,UnicodeError,RecursionError,json.JSONDecodeError) as exc:
        raise ValueError('预设文件损坏或版本不兼容') from exc


def resolve(entries, paths):
    # Match only entries from the local catalog, never execute paths from a preset.
    by_file=defaultdict(set)
    for p in paths:
        if p: by_file[Path(p).name.casefold()].add(str(p))
    for item in entries:
        if not item or 'file' not in item: continue
        matches=by_file[item['file'].casefold()]
        if len(matches)==1:
            item['path']=next(iter(matches))
            item.pop('issue',None)
        else:
            item['issue']='多个同名插件，请定位' if matches else '本机未找到，请定位'


def instantiate(item, slot_type, pb):
    if not item or item.get('issue'): return None
    if 'file' not in item: return slot_type(**item)
    path=item['path']
    names=pb.VST3Plugin.get_plugin_names_for_file(path)
    name=item['name'] if len(names)>1 else ''
    slot=slot_type('VST3',path=path,name=name,on=item['on'],wet=item['wet'])
    if item['uid']:
        if class_id(slot.fx)!=item['uid']:
            raise ValueError('VST3 标识不匹配，请检查插件版本')
    elif slot.name.casefold()!=item['name'].casefold():
        raise ValueError('插件名称不匹配')
    if 'flpreset' in item:
        slot.fx.preset_data=item['flpreset']
        # Refresh the host's exposed parameters as well as the processor state.
        slot.fx.raw_state=slot.fx.raw_state
    else:
        slot.fx.raw_state=item['state']
    return slot
