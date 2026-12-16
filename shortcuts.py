"""Global shortcuts on a dedicated Windows message queue, independent of Tk."""
import ctypes as c
from ctypes import wintypes as wt
import threading
from collections import deque
from time import monotonic

MODS={'Ctrl+Alt':3,'Ctrl+Shift':6,'Alt+Shift':5,'Ctrl':2,'Alt':1,'无':0}
KEYS={**{str(i):48+i for i in range(10)},**{'F'+str(i):111+i for i in range(1,12)}}
user=c.WinDLL('user32',use_last_error=True)
user.PeekMessageW.argtypes=[c.POINTER(wt.MSG),wt.HWND,wt.UINT,wt.UINT,wt.UINT]

class Shortcuts:
    def __init__(self):
        self.events=deque(maxlen=8)
        self.failed=[]
        self.halt=threading.Event()
        self.thread=None
    def stop(self):
        self.halt.set()
        if self.thread: self.thread.join()
        self.thread=None
        self.events.clear()
        self.failed.clear()
    def start(self,pairs):
        self.stop()
        ready=threading.Event()
        self.halt.clear()
        def run():
            registered=[]
            msg=wt.MSG()
            try:
                for i,(mod,key) in enumerate(pairs):
                    if user.RegisterHotKey(None,100+i,MODS[mod]|0x4000,KEYS[key]):
                        registered.append(100+i)
                    else: self.failed.append(i)
                ready.set()
                while not self.halt.wait(.012):
                    while user.PeekMessageW(c.byref(msg),None,0x312,0x312,1):
                        if msg.wParam in registered:
                            self.events.append((monotonic(),msg.wParam-100))
            finally:
                for ident in registered: user.UnregisterHotKey(None,ident)
                ready.set()
        self.thread=threading.Thread(target=run,daemon=True)
        self.thread.start()
        ready.wait()
