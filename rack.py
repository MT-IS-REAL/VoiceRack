import os, sys, json, base64, math, traceback
from pathlib import Path
from collections import deque
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import numpy as np
import pedalboard as pb
import sounddevice as sd
from shortcuts import Shortcuts, MODS, KEYS
from editor_window import show_editor
import chain_files as chains
from time import monotonic
from threading import Lock
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

RATE = 48000
VST = str(Path(os.environ.get('CommonProgramFiles', r'C:\Program Files\Common Files'))/'VST3')
STATE = ROOT/'session.json'
# Parameter name, label, minimum, maximum, initial value, step
freq = ('cutoff_frequency_hz','频率 Hz',30,500,85,5)
th = ('threshold_db','阈值 dB',-80,0,-48,1)
rel = ('release_ms','释放 ms',10,600,150,5)
ratio = ('ratio','压缩比',1,20,3,.1)
attack = ('attack_ms','启动 ms',.1,60,5,.1)
gain = ('gain_db','增益 dB',-18,18,3,.5)
class Modulator:
    def __init__(self,rate_hz=65,depth=1):
        self.rate_hz,self.depth=rate_hz,depth
        self.reset()
    def reset(self):
        self.phase=0
    def __call__(self,x,rate,**kwargs):
        step=2*math.pi*self.rate_hz/rate
        wave=np.cos(self.phase+step*np.arange(x.shape[1])).astype(np.float32)
        self.phase=(self.phase+step*x.shape[1])%(2*math.pi)
        return x*((1-self.depth)+self.depth*wave)

FX = {
 '环形调制':(Modulator,('rate_hz','频率 Hz',1,180,65,1),('depth','深度',0,1,1,.01)),
 '位深破坏':(pb.Bitcrush,('bit_depth','位深',3,16,6,1)),
 '高通滤波':(pb.HighpassFilter,freq),
 '噪声门':(pb.NoiseGate,th,ratio[:4]+(10,.1),attack[:4]+(1,.1),rel),
 '峰值均衡':(pb.PeakFilter,('cutoff_frequency_hz','频率 Hz',50,12000,3200,10),gain,('q','Q 值',.1,8,1,.1)),
 '压缩器':(pb.Compressor,th[:4]+(-20,1),ratio,attack,rel),
 '增益':(pb.Gain,gain),
 '低通滤波':(pb.LowpassFilter,('cutoff_frequency_hz','频率 Hz',500,18000,4200,50)),
 '失真':(pb.Distortion,('drive_db','驱动 dB',0,36,9,.5)),
 '延迟':(pb.Delay,('delay_seconds','时间 s',.01,1,.2,.01),('feedback','反馈',0,.9,.25,.01),('mix','混合',0,1,.18,.01)),
 '混响':(pb.Reverb,('room_size','空间',0,1,.4,.01),('damping','阻尼',0,1,.5,.01),('dry_level','干声',0,1,.5,.01),('wet_level','湿声',0,1,.08,.01)),
 '合唱':(pb.Chorus,('rate_hz','速率 Hz',.1,10,1,.1),('depth','深度',0,1,.25,.01),('mix','混合',0,1,.25,.01)),
 '限制器':(pb.Limiter,th[:4]+(-2,1),rel)
}
PRESETS={'清晰通话':['高通滤波','噪声门','峰值均衡','压缩器','增益'],
         '电台对讲':['高通滤波','低通滤波','压缩器','失真'],
         '空间人声':['高通滤波','压缩器','合唱','混响'],'空白':[]}

PRESETS.update({
    '欠费电喇叭':['高通滤波','增益','失真','位深破坏','低通滤波','增益'],
    '冰箱成精':['高通滤波','环形调制','合唱','增益'],
    '骑车过减速带':['高通滤波','环形调制','压缩器','增益'],
    '厕所开演唱会':['高通滤波','压缩器','延迟','混响'],
    '外星人来电':['高通滤波','环形调制','低通滤波','延迟']
})

class Slot:
    def __init__(self,key,path='',name='',state='',params=None,on=True,wet=100):
        self.key,self.path,self.on,self.wet=key,path,on,wet
        if path:
            self.fx=pb.load_plugin(path,plugin_name=name) if name else pb.load_plugin(path)
            if self.fx.is_instrument: raise ValueError('请选择音频效果器')
            if state: self.fx.raw_state=base64.b64decode(state)
            self.name=self.fx.name
        else:
            cls,*fields=FX[key]
            self.fx=cls(**(params or {p[0]:p[4] for p in fields}))
            self.name=key
        self.board=self.fx if isinstance(self.fx,Modulator) else pb.Pedalboard([self.fx])
    def dump(self):
        d=dict(key=self.key,on=self.on,wet=self.wet)
        if self.path:
            d.update(path=self.path,name=self.name,state=base64.b64encode(self.fx.raw_state).decode())
        else:
            d.update(params={p[0]:getattr(self.fx,p[0]) for p in FX[self.key][1:]})
        return d

def preset(name):
    slots=[Slot(k) for k in PRESETS[name]]
    if name=='电台对讲':
        slots[0].fx.cutoff_frequency_hz=300
        slots[-1].wet=35
    if name=='欠费电喇叭':
        slots[0].fx.cutoff_frequency_hz=420
        slots[1].fx.gain_db=8
        slots[2].fx.drive_db=11
        slots[3].fx.bit_depth=5
        slots[4].fx.cutoff_frequency_hz=2700
        slots[5].fx.gain_db=-13
    elif name=='冰箱成精':
        slots[1].fx.rate_hz=53
        slots[1].fx.depth=.82
        slots[2].fx.mix=.32
    elif name=='骑车过减速带':
        slots[1].fx.rate_hz=8
        slots[1].fx.depth=.48
    elif name=='厕所开演唱会':
        slots[2].fx.delay_seconds=.145
        slots[2].fx.feedback=.36
        slots[2].fx.mix=.27
        slots[3].fx.room_size=.86
        slots[3].fx.wet_level=.24
        slots[3].fx.dry_level=.41
    elif name=='外星人来电':
        slots[1].fx.rate_hz=142
        slots[1].fx.depth=.9
        slots[2].fx.cutoff_frequency_hz=3300
        slots[3].fx.delay_seconds=.09
        slots[3].fx.mix=.29
    return slots+[None]*(10-len(slots))

class Engine:
    def __init__(self):
        self.lock=Lock()
        self.retired=[]
        self.inflight=None
        self.slots=preset('清晰通话')
        self.pre=self.post=0
        self.ch=0
        self.mute=self.bypass=False
        self.peaks=[0,0]
        self.stream=self.monitor=None
        self.preview=False
        self.listen_dry=False
        self.listen_level=.20
        self.queue=deque(maxlen=5)
        self.error=''
        self.drops=0
    def mono(self,data):
        return data[:,self.ch] if self.ch<2 else data.mean(axis=1)
    def process(self,data):
        with self.lock:
            slots,pre,post=self.slots,self.pre,self.post
            self.inflight=slots
        x=self.mono(data)
        x=np.stack((x,x))*10**(pre/20)
        self.peaks[0]=max(self.peaks[0],float(np.max(np.abs(x))))
        if not self.bypass:
            for s in slots:
                if not s or not s.on or not s.wet: continue
                y=s.board(x,RATE,buffer_size=len(data),reset=False)
                if y.shape!=x.shape:
                    if y.size==0: y=np.zeros_like(x)
                    elif y.shape[0]==2 and y.shape[1]<len(data):
                        y=np.pad(y,((0,0),(len(data)-y.shape[1],0)))
                    else: raise ValueError('插件输出格式不匹配 '+s.name)
                x=y if s.wet==100 else x+(y-x)*(s.wet*.01)
        x=x*10**(post/20)
        if not np.isfinite(x).all(): raise ValueError('效果器输出异常')
        if self.mute: x.fill(0)
        self.peaks[1]=max(self.peaks[1],float(np.max(np.abs(x))))
        return np.clip(x.T,-.98,.98)
    def callback(self,i,o,n,t,status):
        if status: self.drops+=1
        o.fill(0)
        if self.error: return
        try:
            wet=self.process(i)
            if not self.preview: o[:]=wet
            if self.preview or self.monitor is not None:
                signal=self.mono(i)[:,None] if self.listen_dry else wet
                heard=signal*(0.0 if self.mute else self.listen_level)
                if self.preview: o[:]=heard
                else: self.queue.append(heard)
        except Exception as e: self.error=str(e) or type(e).__name__
        finally:
            self.inflight=None
    def listen(self,o,*args):
        if self.mute or self.error:
            self.queue.clear()
            o.fill(0)
            return
        try: o[:]=self.queue.popleft()
        except IndexError: o.fill(0)
    def set_monitor(self,device):
        old,self.monitor=self.monitor,None
        if old is not None: old.close()
        self.queue.clear()
        if device is None: return
        if not self.stream or self.preview or device==self.output:
            raise ValueError('请选择独立的耳机设备')
        extra=sd.OutputStream(device=device,callback=self.listen,**self.opts)
        try:
            extra.start()
            self.monitor=extra
        except Exception:
            extra.close()
            raise
    def start(self,src,dst,mon,block,preview=False):
        if dst is None or dst==mon or (preview and mon is not None):
            raise ValueError('请核对耳机和发送设备')
        self.error=''
        self.drops=0
        self.queue.clear()
        self.preview=preview
        self.output=dst
        self.opts=dict(channels=2,samplerate=RATE,blocksize=block,dtype='float32',latency='low')
        try:
            for s in self.slots:
                if s: s.fx.reset()
            self.stream=sd.Stream(device=(src,dst),callback=self.callback,**self.opts)
            if mon is not None: self.set_monitor(mon)
            self.stream.start()
        except Exception:
            self.stop()
            raise
    def stop(self):
        if self.stream: self.stream.close()
        self.stream=None
        self.preview=False
        self.set_monitor(None)

BG='#171d22'
PANEL='#232c33'
ROW='#313d46'
FG='#e8eef1'
DIM='#a3b5bf'
GREEN='#86e4a3'
ORANGE='#ffb465'
FONT='Microsoft YaHei UI'
def frame(parent,bg=PANEL,**kw): return tk.Frame(parent,bg=bg,**kw)
def label(parent,text,color=FG,size=10,**kw):
    return tk.Label(parent,text=text,bg=parent['bg'],fg=color,font=(FONT,size),**kw)
def button(parent,text,cmd,bg=ROW,fg=FG,**kw):
    return tk.Button(parent,text=text,command=cmd,bg=bg,fg=fg,activebackground=ORANGE,
        activeforeground=BG,font=(FONT,10),relief='flat',bd=0,cursor='hand2',padx=9,pady=5,**kw)
def slider(parent,lo,hi,val,step,cmd):
    w=tk.Scale(parent,orient='horizontal',from_=lo,to=hi,resolution=step,showvalue=False,
        bg=parent['bg'],troughcolor=BG,activebackground=ORANGE,highlightthickness=0,
        sliderrelief='flat',sliderlength=14,width=13,bd=1,fg=FG)
    w.set(val)
    w.configure(command=lambda v:cmd(float(v)))
    return w

class App:
    def __init__(self,r):
        self.r=r
        self.e=e=Engine()
        self.sel=0
        r.title('VoiceRack   /   语音混音器')
        r.configure(bg=BG)
        r.resizable(False,False)
        r.protocol('WM_DELETE_WINDOW',self.close)
        r.report_callback_exception=lambda t,v,b:messagebox.showerror('VoiceRack',str(v))
        devices=[d for d in sd.query_devices() if sd.query_hostapis(d['hostapi'])['name']=='Windows WASAPI']
        self.ins={d['name']:d['index'] for d in devices if d['max_input_channels']>=2 and 'VB-Audio' not in d['name']}
        self.outs={d['name']:d['index'] for d in devices if d['max_output_channels']>=2}
        head=frame(r,BG)
        head.pack(fill='x',padx=16,pady=10)
        label(head,'VoiceRack',GREEN,17).pack(side='left')
        label(head,'   /   MIC INSERTS     •     48 kHz',DIM,9).pack(side='left')
        button(head,'插件管理器',lambda:self.menu(self.sel)).pack(side='left',padx=12)
        self.run=button(head,'▶  开始传输',self.toggle,GREEN,BG,width=14)
        self.run.pack(side='right')
        self.mute=button(head,'静音',self.silence)
        self.mute.pack(side='right',padx=8)
        self.dry=button(head,'全局旁通',self.bypass)
        self.dry.pack(side='right')
        io=frame(r)
        io.pack(fill='x',padx=16)
        self.controls=[]
        def combo(title,values,width,col,row=0,prefer=''):
            label(io,title,DIM,9).grid(row=row,column=col,padx=7,pady=8)
            w=ttk.Combobox(io,values=list(values),state='readonly',width=width,font=(FONT,9))
            w.grid(row=row,column=col+1,padx=6,pady=8,sticky='ew')
            if values: w.set(next((v for v in values if prefer in v),next(iter(values))))
            self.controls.append(w)
            return w
        self.src=combo('麦克风',self.ins,31,0)
        self.channel=combo('通道',['1 左','2 右','合并'],7,2)
        self.dst=combo('发送至',self.outs,34,4,prefer='VB-Audio')
        # Never default to an arbitrary speaker when the virtual cable is absent.
        if 'VB-Audio' not in self.dst.get():
            self.dst.set('')
        phones=[n for n in self.outs if 'VB-Audio' not in n and 'ToDesk' not in n]
        self.mon=combo('耳机设备',phones,31,0,1)
        self.block=combo('缓冲',['240','480','960'],7,2,1,'480')
        monitor=frame(io)
        monitor.grid(row=1,column=4,columnspan=2,sticky='ew',padx=6,pady=3)
        self.listen_button=button(monitor,'仅监听',self.toggle_monitor,width=7)
        self.listen_button.pack(side='left')
        self.listen_mode=ttk.Combobox(monitor,values=['效果声','原声'],width=7,state='readonly')
        self.listen_mode.current(0)
        self.listen_mode.bind('<<ComboboxSelected>>',self.change_mode)
        self.listen_mode.pack(side='left',padx=5)
        self.level_text=label(monitor,'20%',DIM,9,width=5)
        self.level_text.pack(side='right')
        self.level=slider(monitor,0,100,20,1,self.change_level)
        self.level.config(length=78)
        self.level.pack(side='left',fill='x',expand=True)
        self.quickbar()
        mid=frame(r,BG)
        mid.pack(fill='both',padx=16,pady=6)
        left=frame(mid)
        left.pack(side='left',fill='y')
        bar=frame(left)
        bar.pack(fill='x',padx=8,pady=7)
        self.preset=ttk.Combobox(bar,values=list(PRESETS)+list(self.bank['custom']),width=11,state='readonly')
        self.preset.set('选择预设')
        self.preset.pack(side='left')
        self.preset.bind('<<ComboboxSelected>>',lambda _:self.recall(self.preset.get()))
        self.import_btn=button(bar,'导入 ▾',self.import_menu)
        self.import_btn.pack(side='left',padx=3)
        for txt,fn in [('导出',self.save),('↑',lambda:self.move(-1)),('↓',lambda:self.move(1)),('移除',lambda:self.put(None))]:
            button(bar,txt,fn).pack(side='left',padx=3)
        self.rows=[]
        for i in range(10):
            row=frame(left,ROW)
            row.pack(fill='x',padx=8,pady=2)
            lamp=button(row,'●',lambda i=i:self.flip(i))
            lamp.pack(side='left')
            name=button(row,'',lambda i=i:self.select(i) if self.e.slots[i] else self.menu(i),width=23,anchor='w')
            name.pack(side='left')
            name.bind('<Button-3>',lambda ev,i=i:self.menu(i))
            add=button(row,'▾',lambda i=i:self.menu(i))
            add.pack(side='left')
            wet=label(row,'',DIM,9,width=5)
            wet.pack(side='left')
            self.rows.append((lamp,name,add,wet))
        right=frame(mid,width=350,height=420)
        right.pack(side='left',fill='both',expand=True,padx=(10,0))
        right.pack_propagate(False)
        for attr,title in [('pre','输入'),('post','输出')]:
            self.parameter(right,title+' dB',-24,24,0,.5,lambda v,k=attr:setattr(e,k,v))
            meter=tk.Canvas(right,height=6,bg=BG,highlightthickness=0)
            meter.pack(fill='x',padx=14,pady=3)
            setattr(self,attr,meter)
        self.edit=frame(right)
        self.edit.pack(fill='both',padx=6,pady=6)
        self.status=label(r,'',DIM,9)
        self.status.pack(anchor='w',padx=16,pady=(0,10))
        self.select(0)
        if STATE.exists():
            try: self.restore(STATE,True)
            except Exception as ex:
                self.autosave=False
                messagebox.showwarning('上次配置无法恢复',str(ex)+'\n原配置将保留，请用导出保存新配置。')
        self.tick()
        self.poll_keys()
    def quickbar(self):
        self.bankpath=ROOT/'quick.json'
        self.keys=Shortcuts()
        self.hot=tk.BooleanVar(self.r,False)
        self.active=None
        names=['清晰通话','欠费电喇叭','冰箱成精','骑车过减速带','厕所开演唱会','外星人来电']
        self.bank=dict(custom={},pads=[[n,'Ctrl+Alt',str(i+1)] for i,n in enumerate(names)])
        if self.bankpath.exists():
            try:
                data=json.loads(self.bankpath.read_text(encoding='utf8'))
                if len(data['pads'])!=6 or not isinstance(data['custom'],dict): raise ValueError()
                for n,m,k in data['pads']:
                    if m not in MODS or k not in KEYS or (n not in PRESETS and n not in data['custom']): raise ValueError()
                self.bank=data
            except Exception:
                messagebox.showwarning('快捷预设','quick.json 无法读取，先使用默认槽位。保存前请备份原文件。')
        row=frame(self.r,BG)
        row.pack(fill='x',padx=14,pady=(6,0))
        self.pads=[]
        for i in range(6):
            row.columnconfigure(i,weight=1,uniform='pad')
            b=button(row,'',lambda j=i:self.recall(self.bank['pads'][j][0],j),width=1)
            b.config(font=(FONT,9),padx=1,pady=3)
            b.grid(row=0,column=i,sticky='ew',padx=2)
            b.bind('<Button-3>',lambda ev,j=i:self.configure_pad(j))
            self.pads.append(b)
        switches=frame(row,BG)
        switches.grid(row=0,column=6,padx=(5,0))
        tk.Checkbutton(switches,text='全局热键',variable=self.hot,command=self.register,
            bg=BG,fg=GREEN,selectcolor=ROW,activebackground=BG,activeforeground=GREEN,
            font=(FONT,9),pady=0).pack()
        label(switches,'右键编辑槽位',DIM,8).pack()
        self.paint_pads()
    def paint_pads(self):
        for i,(name,mod,key) in enumerate(self.bank['pads']):
            short=key if mod=='无' else mod+'+'+key
            if i in self.keys.failed: short='冲突 '+short
            title=name if len(name)<=7 else name[:6]+'…'
            self.pads[i].config(text=title+'\n'+short,bg='#395948' if self.active==i else ROW,
                fg=ORANGE if i in self.keys.failed else GREEN if self.active==i else FG)
    def register(self):
        if self.hot.get(): self.keys.start([(m,k) for _,m,k in self.bank['pads']])
        else: self.keys.stop()
        self.paint_pads()
        if self.keys.failed:
            messagebox.showwarning('快捷键冲突','槽位 '+','.join(str(i+1) for i in self.keys.failed)+' 注册失败，请右键换键。')
    def poll_keys(self):
        self.r.after(25,self.poll_keys)
        if not self.keys.events: return
        stamp,i=self.keys.events.pop()
        self.keys.events.clear()
        if monotonic()-stamp<.35 and not self.r.grab_current():
            self.recall(self.bank['pads'][i][0],i)
    def recall(self,name,index=None):
        if name in PRESETS:
            slots,gains=preset(name),[0,0]
        else:
            d=self.bank['custom'][name]
            slots=[Slot(**s) if s else None for s in d['slots']]
            gains=d['gains']
        self.replace(slots,gains)
        self.preset.set(name)
        self.active=index
        self.paint_pads()
    def store_pad(self,i,name,mod,key,capture):
        name=name.strip()
        if not name or len(name)>24: raise ValueError('预设名须为 1 到 24 个字')
        if mod=='无' and key.isdigit(): raise ValueError('数字键需要搭配组合键')
        if any(j!=i and (m,k)==(mod,key) for j,(_,m,k) in enumerate(self.bank['pads'])):
            raise ValueError('这个快捷键已分配给其他槽位')
        custom=self.bank['custom'].copy()
        if capture:
            if name in PRESETS: raise ValueError('请为自定义预设取一个新名字，内置预设会保留')
            custom[name]=dict(slots=[s.dump() if s else None for s in self.e.slots],
                              gains=[w.get() for w in self.gains])
        elif name not in PRESETS and name not in custom:
            raise ValueError('请选择已有预设')
        pads=self.bank['pads'].copy()
        pads[i]=[name,mod,key]
        bank=dict(custom=custom,pads=pads)
        tmp=self.bankpath.with_suffix('.json.tmp')
        tmp.write_text(json.dumps(bank,ensure_ascii=False,indent=2),encoding='utf8')
        tmp.replace(self.bankpath)
        self.bank=bank
        self.preset.config(values=list(PRESETS)+list(custom))
        if capture:
            self.preset.set(name)
            self.active=i
        elif self.active==i: self.active=None
        self.register()
    def configure_pad(self,i):
        w=tk.Toplevel(self.r)
        w.title('快捷预设 %02d'%(i+1))
        w.config(bg=PANEL)
        w.transient(self.r)
        w.resizable(False,False)
        w.grab_set()
        old,m,k=self.bank['pads'][i]
        label(w,'槽位 %02d    /    快捷键'%(i+1),GREEN,12).pack(anchor='w',padx=16,pady=10)
        def line():
            box=frame(w)
            box.pack(fill='x',padx=16,pady=6)
            return box
        def choice(box,values,value,width):
            c=ttk.Combobox(box,values=list(values),state='readonly',width=width)
            c.set(value)
            c.pack(side='left',padx=(0,6))
            return c
        row=line()
        mod=choice(row,MODS,m,14)
        key=choice(row,KEYS,k,7)
        label(row,'单键可选 F1 到 F11',DIM,9).pack(side='left')
        label(w,'分配已有预设',FG).pack(anchor='w',padx=16,pady=(10,0))
        row=line()
        existing=choice(row,list(PRESETS)+list(self.bank['custom']),old,24)
        def save(capture):
            name=entry.get().strip() if capture else existing.get()
            if capture and name in self.bank['custom']:
                if not messagebox.askyesno('覆盖预设','覆盖「'+name+'」？引用它的槽位都会更新。',parent=w): return
            try: self.store_pad(i,name,mod.get(),key.get(),capture)
            except Exception as ex:
                messagebox.showerror('未保存',str(ex),parent=w)
                return
            w.destroy()
        button(row,'应用分配',lambda:save(False)).pack(side='right')
        label(w,'把当前效果链和增益保存为自定义预设',FG).pack(anchor='w',padx=16,pady=(12,0))
        row=line()
        entry=ttk.Entry(row,width=26,font=(FONT,10))
        entry.pack(side='left',padx=(0,8))
        if old in self.bank['custom']: entry.insert(0,old)
        button(row,'保存并分配',lambda:save(True),GREEN,BG).pack(side='right')
        label(w,'保存后也可从主界面的预设列表调用。',DIM,9).pack(anchor='w',padx=16,pady=10)
        w.bind('<Escape>',lambda _:w.destroy())
    def parameter(self,parent,title,lo,hi,value,step,apply):
        row=frame(parent)
        row.pack(fill='x',padx=8,pady=4)
        label(row,title,DIM,9,width=9,anchor='w').pack(side='left')
        read=label(row,format(value,'.4g'),FG,9,width=6)
        read.pack(side='right')
        def change(v):
            apply(v)
            read.config(text=format(v,'.4g'))
        w=slider(row,lo,hi,value,step,change)
        w.pack(side='left',fill='x',expand=True)
        if parent!=getattr(self,'edit',None):
            if not hasattr(self,'gains'): self.gains=[]
            self.gains.append(w)
    def refresh(self):
        for i,(lamp,name,add,wet) in enumerate(self.rows):
            s=self.e.slots[i]
            lamp.config(fg=GREEN if s and s.on else '#697983')
            name.config(text='%02d    %s'%(i+1,s.name if s else '＋  添加效果器'),
                        fg=ORANGE if i==self.sel else FG if s else DIM,
                        bg='#45525a' if i==self.sel else ROW)
            wet.config(text=('%d%%'%s.wet) if s else '')
    def select(self,i):
        self.sel=i
        self.refresh()
        for w in self.edit.winfo_children(): w.destroy()
        s=self.e.slots[i]
        label(self.edit,'SLOT %02d    /    '%(i+1)+(s.name if s else '空插槽'),ORANGE,11).pack(anchor='w',padx=8,pady=8)
        if not s:
            button(self.edit,'＋  添加效果器',lambda:self.menu(i)).pack(pady=10)
            return
        def mix(v):
            s.wet=int(v)
            self.refresh()
        self.parameter(self.edit,'湿声 %',0,100,s.wet,1,mix)
        if s.path:
            button(self.edit,'打开插件界面',lambda:show_editor(self.r.winfo_id(),s.fx)).pack(pady=10)
            label(self.edit,'点窗口右上角 × 关闭编辑器，效果仍保留',DIM,9).pack()
        else:
            for key,title,lo,hi,initial,step in FX[s.key][1:]:
                self.parameter(self.edit,title,lo,hi,getattr(s.fx,key),step,lambda v,k=key:setattr(s.fx,k,v))
    def menu(self,i):
        self.select(i)
        Browser(self,i)
    def plugin(self,folder):
        path=filedialog.askdirectory(initialdir=VST) if folder else filedialog.askopenfilename(initialdir=VST,filetypes=[('VST3','*.vst3')])
        if not path: return
        if not path.lower().endswith('.vst3'): raise ValueError('请选择以 .vst3 结尾的插件文件或目录')
        self.load_path(path)
    def load_path(self,path):
        names=pb.VST3Plugin.get_plugin_names_for_file(path)
        if len(names)<=1: self.put(Slot('VST3',path))
        else:
            m=tk.Menu(self.r,tearoff=False)
            for name in names: m.add_command(label=name,command=lambda n=name:self.put(Slot('VST3',path,n)))
            m.tk_popup(self.r.winfo_pointerx(),self.r.winfo_pointery())
    def replace(self,slots,gains=None):
        if len(slots)!=10: raise ValueError('无效的效果链')
        if gains is None: gains=[w.get() for w in self.gains]
        if len(gains)!=2 or not all(-24<=v<=24 for v in gains): raise ValueError('无效增益')
        if self.e.stream:
            probe=Engine()
            probe.slots=slots
            probe.process(np.zeros((int(self.block.get()),2),dtype=np.float32))
        with self.e.lock:
            self.e.retired.append(self.e.slots)
            self.e.slots=slots
            self.e.pre,self.e.post=gains
        for w,v in zip(self.gains,gains): w.set(v)
        self.active=None
        self.paint_pads()
        self.preset.set('选择预设')
        self.select(0)
    def put(self,s):
        if self.e.stream and not self.e.preview: self.toggle()
        with self.e.lock:
            old=self.e.slots
            slots=old.copy()
            slots[self.sel]=s
            self.e.retired.append(old)
            self.e.slots=slots
        self.select(self.sel)
    def move(self,d):
        i=self.sel
        j=i+d
        if 0<=j<10:
            slots=self.e.slots.copy()
            slots[i],slots[j]=slots[j],slots[i]
            self.e.slots=slots
            self.select(j)
    def flip(self,i):
        s=self.e.slots[i]
        if s: s.on=not s.on
        self.refresh()
    def bypass(self):
        self.e.bypass=not self.e.bypass
        self.dry.config(bg=ORANGE if self.e.bypass else ROW,fg=BG if self.e.bypass else FG)
    def silence(self):
        self.e.mute=not self.e.mute
        self.mute.config(bg='#db5360' if self.e.mute else ROW,text='已静音' if self.e.mute else '静音')
    def change_level(self,value):
        self.e.listen_level=value/100
        self.level_text.config(text='%d%%'%value)
    def change_mode(self,*args):
        self.e.listen_dry=self.listen_mode.current()==1
        self.e.queue.clear()
    def sync_audio(self):
        e=self.e
        for w in self.controls: w.config(state='disabled' if e.stream else 'readonly')
        sending=bool(e.stream and not e.preview)
        listening=e.preview or e.monitor is not None
        if not listening: self.mon.config(state='readonly')
        if e.preview: self.dst.config(state='readonly')
        self.run.config(text=('■  停止全部' if listening else '■  停止传输') if sending else '▶  开始传输',
                        bg=ORANGE if sending else GREEN)
        self.listen_button.config(text='停止监听' if listening else ('开启监听' if sending else '仅监听'),
                                  bg=GREEN if listening else ROW,fg=BG if listening else FG)
    def toggle_monitor(self):
        e=self.e
        try:
            if e.preview: e.stop()
            elif e.monitor is not None: e.set_monitor(None)
            else:
                mon=self.outs.get(self.mon.get())
                if mon is None or self.mon.get() not in self.mon['values']:
                    raise ValueError('请选择耳机输出')
                if mon==self.outs.get(self.dst.get()):
                    raise ValueError('耳机监听和发送设备不能相同')
                if e.stream: e.set_monitor(mon)
                else:
                    e.ch=self.channel.current()
                    if self.src.get() not in self.ins:
                        raise ValueError('请选择支持双通道输入的 WASAPI 麦克风或声卡')
                    e.start(self.ins[self.src.get()],mon,None,int(self.block.get()),preview=True)
        finally: self.sync_audio()
    def toggle(self):
        e=self.e
        try:
            if e.stream and not e.preview: e.stop()
            else:
                if self.src.get() not in self.ins:
                    raise ValueError('请选择支持双通道输入的 WASAPI 麦克风或声卡')
                if self.dst.get() not in self.outs:
                    raise ValueError('请先选择「发送至」设备，例如虚拟声卡的播放端。自己试听可点「仅监听」。')
                src=self.ins[self.src.get()]
                dst=self.outs[self.dst.get()]
                mon=self.outs[self.mon.get()] if e.preview else None
                if dst==mon: raise ValueError('监听与发送设备不能相同')
                if e.preview: e.stop()
                e.ch=self.channel.current()
                e.start(src,dst,mon,int(self.block.get()))
        finally: self.sync_audio()
    def tick(self):
        e=self.e
        e.retired[:]=[chain for chain in e.retired if chain is e.inflight]
        if e.stream and (e.error or not e.stream.active):
            e.stop()
            self.sync_audio()
            messagebox.showerror('音频中断',e.error or '设备已断开，请重新启动软件')
        elif e.monitor is not None and not e.monitor.active:
            e.set_monitor(None)
            self.sync_audio()
            messagebox.showwarning('耳机已断开','监听已停止，仍在传输。')
        for i,c in enumerate((self.pre,self.post)):
            v=e.peaks[i]
            e.peaks[i]=v*.65
            c.delete('all')
            c.create_rectangle(0,0,c.winfo_width()*min(1,max(0,1+math.log10(max(1e-5,v))/3)),7,
                               fill='#ff625c' if v>=.98 else ORANGE if v>.7 else GREEN,outline='')
        msg='待机    •    戴耳机、调低音量后点「仅监听」调音    •    游戏麦克风选虚拟声卡的录音端'
        if e.stream:
            mode='仅监听 · 未传输' if e.preview else ('传输 + 监听' if e.monitor is not None else '传输中')
            if e.preview or e.monitor is not None: mode+='  /  '+self.listen_mode.get()
            msg=mode+'    •    设备延迟 %.0f ms    •    回调负载 %.0f%%    •    异常块 %d'%(sum(e.stream.latency)*1000,e.stream.cpu_load*100,e.drops)
            if e.mute: msg='已静音    /    '+msg
        self.status.config(text=msg)
        self.r.after(65,self.tick)
    def write(self,path):
        d=dict(slots=[s.dump() if s else None for s in self.e.slots],
               gains=[w.get() for w in self.gains],devices=[w.get() for w in self.controls],
               listen_volume=self.level.get())
        tmp=path.with_suffix('.json.tmp')
        tmp.write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf8')
        tmp.replace(path)
    def restore(self,path,devices=False):
        d=json.loads(path.read_text(encoding='utf8'))
        if len(d['slots'])!=10: raise ValueError('无效的插槽数量')
        self.replace([Slot(**s) if s else None for s in d['slots']],d['gains'])
        if devices:
            for w,v in zip(self.controls,d['devices']):
                if v in w['values']: w.set(v)
            self.level.set(d.get('listen_volume',20))
            self.change_level(self.level.get())
    def save(self):
        folder=ROOT/'Presets'
        folder.mkdir(exist_ok=True)
        name=self.preset.get()
        if not name or name=='选择预设': name='我的效果链'
        name=''.join(c if c not in '<>:"/\\|?*' and c.isprintable() else '_' for c in name)
        path=filedialog.asksaveasfilename(parent=self.r,title='导出单条效果链',initialdir=folder,
            initialfile=name+'.vrack',defaultextension='.vrack',filetypes=[('VoiceRack 效果链','*.vrack')])
        if not path: return
        chains.export_chain(Path(path),self.e.slots,[w.get() for w in self.gains])
        vendors=list(dict.fromkeys(s.name for s in self.e.slots if s and s.path))
        note='接收方需自行安装兼容的 VST3 插件。\n'+'、'.join(vendors) if vendors else '这条效果链只使用 VoiceRack 内置效果。'
        messagebox.showinfo('已导出效果链',path+'\n\n'+note,parent=self.r)
    def import_menu(self):
        menu=tk.Menu(self.r,tearoff=False,bg=ROW,fg=FG,font=(FONT,10))
        menu.add_command(label='从文件导入…',command=self.load)
        menu.add_command(label='FL 混音器预设…',command=lambda:self.load(True))
        b=self.import_btn
        menu.tk_popup(b.winfo_rootx(),b.winfo_rooty()+b.winfo_height())
    def load(self,fl=False):
        folder=chains.FL_DIR if fl else ROOT/'Presets'
        types=[('FL 混音器预设','*.fst')] if fl else [
            ('所有效果链','*.vrack *.fst *.json'),('VoiceRack 效果链','*.vrack'),
            ('FL 混音器预设','*.fst'),('旧版效果链','*.json')]
        path=filedialog.askopenfilename(parent=self.r,title='导入效果链',filetypes=types,
            initialdir=folder if folder.is_dir() else ROOT)
        if path: ChainPreview(self,Path(path))
    def close(self):
        self.keys.stop()
        self.e.stop()
        if getattr(self,'autosave',True):
            try: self.write(STATE)
            except Exception as ex: messagebox.showwarning('配置保存失败',str(ex))
        self.r.destroy()

class ChainPreview:
    def __init__(self,app,path):
        self.app=app
        self.path=path
        self.entries,self.gains=chains.read_chain(path,FX)
        if any(i and 'file' in i for i in self.entries):
            import catalog
            chains.resolve(self.entries,(x.path for x in catalog.collect(VST,FX)))
        w=self.w=tk.Toplevel(app.r)
        w.title('VoiceRack   /   导入预览')
        w.configure(bg=BG)
        w.transient(app.r)
        w.resizable(False,False)
        w.grab_set()
        w.bind('<Escape>',lambda _:w.destroy())
        label(w,path.name,GREEN,13,wraplength=535).pack(anchor='w',padx=15,pady=(12,4))
        info='输入 %g dB    /    输出 %g dB    ·    保留本机设备、监听和快捷键'%tuple(self.gains)
        if path.suffix.lower()=='.fst':
            info='FL 混音器  ·  仅导入兼容的 VST3 插槽，不含轨道推子、路由和自动化'
        label(w,info,DIM,9).pack(anchor='w',padx=15,pady=(0,8))
        self.body=frame(w)
        self.body.pack(fill='x',padx=14)
        self.checked=[tk.BooleanVar(w,False) for _ in self.entries]
        self.note=label(w,'',DIM,9,wraplength=525,justify='left')
        self.note.pack(anchor='w',padx=15,pady=(9,2))
        bar=frame(w,BG)
        bar.pack(fill='x',padx=14,pady=10)
        self.apply_btn=button(bar,'导入',self.apply,GREEN,BG)
        self.apply_btn.pack(side='right')
        button(bar,'取消',w.destroy).pack(side='right',padx=7)
        label(bar,'只加载来自可信来源的预设',DIM,9).pack(side='left')
        for i,item in enumerate(self.entries):
            self.checked[i].set(bool(item and not item.get('issue')))
        self.draw()
    def draw(self):
        for w in self.body.winfo_children(): w.destroy()
        for i,item in enumerate(self.entries):
            if item is None: continue
            box=frame(self.body)
            box.pack(fill='x',padx=8,pady=2)
            issue=item.get('issue')
            c=tk.Checkbutton(box,variable=self.checked[i],text='%02d'%(i+1),command=self.summary,
                state='disabled' if issue else 'normal',bg=PANEL,fg=GREEN,activebackground=PANEL,
                activeforeground=GREEN,selectcolor=ROW,font=(FONT,9))
            c.pack(side='left')
            name=item.get('name',item['key'])
            label(box,name,FG,10,width=23,anchor='w').pack(side='left')
            detail=issue or ('VST3' if 'file' in item else '内置')+'   ·   '+(
                '%g%% 湿声'%item['wet'] if item['on'] else '旁通')
            label(box,detail,ORANGE if issue else DIM,9,width=22,anchor='w').pack(side='left')
            if 'file' in item:
                button(box,'定位',lambda j=i:self.locate(j)).pack(side='right')
        self.summary()
    def summary(self):
        count=sum(v.get() for v in self.checked)
        skipped=sum(bool(s) for s in self.entries)-count
        self.note.config(text='将替换当前效果链。%d 个未选或不兼容的插槽将留空，其他插槽保持原位。'%skipped
                         if skipped else '将替换当前效果链，不会覆盖已保存的快捷预设。')
        self.apply_btn.config(text='导入 %d 个效果'%count,state='normal' if count or not any(self.entries) else 'disabled')
    def locate(self,i):
        item=self.entries[i]
        menu=tk.Menu(self.w,tearoff=False,bg=ROW,fg=FG)
        def pick(folder):
            opts=dict(parent=self.w,initialdir=VST,title='定位 '+item['file'])
            p=filedialog.askdirectory(**opts) if folder else filedialog.askopenfilename(
                filetypes=[('VST3','*.vst3')],**opts)
            if not p: return
            if Path(p).suffix.lower()!='.vst3':
                messagebox.showerror('无法定位','请选择 .vst3 文件或目录',parent=self.w)
                return
            item['path']=p
            item.pop('issue',None)
            self.checked[i].set(True)
            self.draw()
        menu.add_command(label='选择 VST3 文件…',command=lambda:pick(False))
        menu.add_command(label='选择 VST3 目录…',command=lambda:pick(True))
        menu.tk_popup(self.w.winfo_pointerx(),self.w.winfo_pointery())
    def apply(self):
        slots=[None]*10
        self.apply_btn.config(state='disabled')
        try:
            for i,item in enumerate(self.entries):
                if not self.checked[i].get(): continue
                self.note.config(text='正在加载 %02d   %s'%(i+1,item.get('name',item['key'])))
                self.w.update_idletasks()
                try: slots[i]=chains.instantiate(item,Slot,pb)
                except Exception as ex:
                    raise ValueError('插槽 %02d  %s\n%s\n请重新定位插件或取消勾选该槽位。'%(
                        i+1,item.get('name',item['key']),ex)) from ex
            self.app.replace(slots,self.gains)
        except Exception as ex:
            self.summary()
            messagebox.showerror('导入失败，原效果链已保留',str(ex),parent=self.w)
            return
        self.app.preset.set(self.path.stem)
        self.w.destroy()

class Browser:
    def __init__(self,app,index):
        import catalog
        self.catalog=catalog
        self.app=app
        self.index=index
        self.file=ROOT/'favorites.json'
        self.stars=set(json.loads(self.file.read_text(encoding='utf8'))) if self.file.exists() else set()
        w=self.w=tk.Toplevel(app.r)
        w.title('VoiceRack   /   插件管理器')
        w.configure(bg=BG)
        w.transient(app.r)
        w.geometry('760x530')
        w.minsize(660,410)
        w.bind('<Escape>',lambda _:w.destroy())
        head=frame(w,BG)
        head.pack(fill='x',padx=14,pady=10)
        label(head,'SLOT %02d    /    插件管理器'%(index+1),GREEN,13).pack(side='left')
        button(head,'重新扫描',self.scan).pack(side='right')
        button(head,'手动选目录',lambda:self.manual(True)).pack(side='right',padx=5)
        button(head,'手动选文件',lambda:self.manual(False)).pack(side='right')
        filters=frame(w)
        filters.pack(fill='x',padx=14)
        label(filters,'搜索',DIM).pack(side='left',padx=8)
        self.query=tk.StringVar(w)
        search=tk.Entry(filters,textvariable=self.query,bg=BG,fg=FG,insertbackground=FG,relief='flat',font=(FONT,11))
        search.pack(side='left',fill='x',expand=True,ipady=4,pady=7)
        self.group=ttk.Combobox(filters,state='readonly',width=13,values=['全部','★ 收藏','FL 效果器','内置','其他 VST3'])
        self.group.current(0)
        self.vendor=ttk.Combobox(filters,state='readonly',width=24)
        for c in (self.group,self.vendor):
            c.pack(side='left',padx=6)
            c.bind('<<ComboboxSelected>>',self.draw)
        button(filters,'清空',self.clear).pack(side='left',padx=4)
        foot=frame(w,BG)
        foot.pack(side='bottom',fill='x',padx=14,pady=10)
        self.count=label(foot,'',DIM,9)
        self.count.pack(side='left')
        self.loadbtn=button(foot,'加载到插槽 %02d'%(index+1),self.load,GREEN,BG)
        self.loadbtn.pack(side='right')
        self.starbtn=button(foot,'☆ 收藏',self.favorite)
        self.starbtn.pack(side='right',padx=6)
        self.info=label(w,'',DIM,9,anchor='w',justify='left',wraplength=625,height=2)
        self.info.pack(side='bottom',fill='x',padx=14)
        box=frame(w)
        box.pack(fill='both',expand=True,padx=14,pady=8)
        style=ttk.Style(w)
        style.layout('Plugins.Treeview',[('Treeview.treearea',{'sticky':'nswe'})])
        style.configure('Plugins.Treeview',background=PANEL,fieldbackground=PANEL,foreground=FG,font=(FONT,10),rowheight=28)
        style.map('Plugins.Treeview',background=[('selected','#426052')],foreground=[('selected','white')])
        t=self.tree=ttk.Treeview(box,columns=('star','name','vendor','source'),show='headings',style='Plugins.Treeview',selectmode='browse')
        for key,title,width in [('star','收藏',54),('name','插件名称',280),('vendor','厂商',190),('source','来源',110)]:
            t.heading(key,text=title)
            t.column(key,width=width,stretch=key!='star',anchor='center' if key=='star' else 'w')
        scroll=ttk.Scrollbar(box,command=t.yview)
        t.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y')
        t.pack(fill='both',expand=True)
        t.bind('<<TreeviewSelect>>',self.details)
        t.bind('<Button-1>',self.click)
        t.bind('<Double-1>',self.double)
        t.bind('<space>',lambda _:self.favorite())
        w.bind('<Return>',lambda _:self.load())
        w.bind('<Control-f>',lambda _:search.focus_set())
        self.query.trace_add('write',self.draw)
        self.scan()
        w.grab_set()
        search.focus_set()
    def clear(self):
        self.group.current(0)
        self.vendor.current(0)
        self.query.set('')
    def scan(self):
        self.items=self.catalog.collect(VST,FX)
        old=self.vendor.get()
        vs=['全部厂商']+sorted({i.vendor for i in self.items},key=str.casefold)
        self.vendor.config(values=vs)
        self.vendor.set(old if old in vs else vs[0])
        self.draw()
    def draw(self,*args,keep=None):
        self.rows=self.catalog.filtered(self.items,self.query.get(),self.group.get(),self.vendor.get(),self.stars)
        t=self.tree
        t.delete(*t.get_children())
        active='0'
        for j,i in enumerate(self.rows):
            if i.uid==keep: active=str(j)
            t.insert('','end',iid=str(j),values=('★' if i.uid in self.stars else '☆',i.name,i.vendor,i.group))
        if self.rows:
            t.selection_set(active)
            t.focus(active)
            t.see(active)
        self.count.config(text='%d 项    /    双击加载，点击星标收藏'%len(self.rows))
        self.details()
    def selected(self):
        ids=self.tree.selection()
        return self.rows[int(ids[0])] if ids else None
    def details(self,*args):
        item=self.selected()
        self.loadbtn.config(state='normal' if item else 'disabled')
        self.starbtn.config(state='normal' if item else 'disabled',text='★ 取消收藏' if item and item.uid in self.stars else '☆ 收藏')
        text='没有匹配项，可清空筛选条件' if not item else item.path or 'VoiceRack 内置效果器'
        if item and item.group=='其他 VST3': text='类型未确认，可能包含音源  ·  '+text
        self.info.config(text=text)
    def click(self,event):
        row=self.tree.identify_row(event.y)
        if row and self.tree.identify_column(event.x)=='#1':
            self.tree.selection_set(row)
            self.favorite()
            return 'break'
    def double(self,event):
        if self.tree.identify_row(event.y) and self.tree.identify_column(event.x)!='#1': self.load()
        return 'break'
    def favorite(self):
        i=self.selected()
        if not i: return
        stars=self.stars^{i.uid}
        tmp=self.file.with_suffix('.json.tmp')
        tmp.write_text(json.dumps(sorted(stars),ensure_ascii=False,indent=2),encoding='utf8')
        tmp.replace(self.file)
        self.stars=stars
        self.draw(keep=i.uid)
    def manual(self,folder):
        self.w.destroy()
        self.app.plugin(folder)
    def load(self):
        item=self.selected()
        if not item: return
        self.w.destroy()
        self.app.select(self.index)
        if item.path: self.app.load_path(item.path)
        else: self.app.put(Slot(item.name))


if __name__=='__main__':
    root=tk.Tk()
    App(root)
    root.mainloop()
