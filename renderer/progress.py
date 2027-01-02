"""Batch progress for the desktop worker and the original read-only movie monitor."""
from datetime import datetime
from statistics import median
import json
import math
import re

STAGES=('depth','prepare','align','recover','paint','encode')
LEGACY=('v9full_layout','v9_prep','v9_align','v9_recover','v9_exact','v9_run')
# Initial seconds/frame from V9 Fast. Replace with actual per-stage timings as
# batches finish. Keep progress weights fixed so recalibration cannot rewind a bar.
WEIGHTS=(.070,.036,.016,.025,.240,.039)

# Desktop worker estimates. Process startup and model loading matter on short
# previews. Per-frame priors are replaced by this machine's matching runs.
STARTUP=(12,9,.6,.7,5,4)
NATIVE=(.080,.305,.014,.041,4.05,.088)
FAST=(*NATIVE[:4],.27,NATIVE[5])

def profile(cfg):
    if cfg.get('resolution')=='4K-vr360':return 'sphere'
    return 'fast' if cfg.get('native_4k_fast') else 'native' if cfg.get('native_4k') else 'hd'

def encode_mode(cfg):
    return cfg.get('resolution','1080p'),cfg.get('encoder','nvenc')

class Forecast:
    """Read only local timing metadata. Never change a render's checkpoint identity."""
    def __init__(self,cfg,job,batches):
        self.mode=profile(cfg)
        rates=list({'sphere':(.30,0,0,0,0,.08),'native':NATIVE,'fast':FAST,'hd':WEIGHTS}[self.mode])
        self.startup=list(STARTUP)
        if self.mode=='sphere':self.startup=[13,0,0,0,0,5]
        if cfg.get('hair_assist'):
            rates[3]+=.18 if self.mode=='hd' else .52
            self.startup[3]+=4
        if self.mode=='hd' and cfg.get('resolution','').startswith('4K'):
            rates[-1]=NATIVE[-1]
        vr=cfg.get('resolution','').endswith('-vr180')
        if vr:
            if cfg.get('vr_edge',0)==2:rates[4]+=.17
            rates[5]+=.02
        self.samples=[[] for _ in STAGES]
        self.previous=[[] for _ in STAGES]
        # The batch limits and stage sequence are shared with the renderer.
        try:
            files=sorted(job.parent.glob('*/timings.json'),key=lambda f:f.stat().st_mtime,reverse=True)
        except OSError:
            files=[]
        for file in files[:48]:
            try:
                root=file.parent
                other=json.loads((root/'request.json').read_text())
                if profile(other)!=self.mode:continue
                if vr!=other.get('resolution','').endswith('-vr180'):continue
                if vr and other.get('vr_edge')!=cfg.get('vr_edge',0):continue
                if bool(other.get('v10_depth'))!=bool(cfg.get('v10_depth')):continue
                if bool(other.get('hair_assist'))!=bool(cfg.get('hair_assist')):continue
                source=root/'source.json'
                if source.stat().st_size>4*1024*1024:continue
                lengths=[b-a for a,b in batches(json.loads(source.read_text())['edges'])]
                samples=json.loads(file.read_text())
                for i,values in enumerate(samples[:len(STAGES)]):
                    if i==5 and encode_mode(other)!=encode_mode(cfg):continue
                    # The saved file retains at most eight seconds/frame samples.
                    for n,rate in zip(lengths[-8:] if len(values)==8 else lengths,values):
                        if n<=0 or not 0<rate<600:continue
                        if n<80:
                            # Tiny jobs mostly measure process startup. Their raw
                            # seconds/frame would badly inflate full movie ETAs.
                            overhead=rate*n-rates[i]*n
                            if 0<overhead<60:self.previous[i].append(overhead)
                        else:
                            net=max(.1*rates[i],rate-self.startup[i]/n)
                            self.samples[i].append(net)
            except (OSError,ValueError,TypeError,KeyError,AttributeError,IndexError):
                continue
        for i in range(len(STAGES)):
            if self.previous[i]:self.startup[i]=median(self.previous[i][:6])
            if self.samples[i]:rates[i]=median(self.samples[i][:12])
        self.rates=rates
        self.recent=[[] for _ in STAGES]
        self.anchor=None

    def plan(self,total,count):
        self.total=total
        self.count=count
        # Frozen progress weights avoid rewinding the meters as rates change.
        self.weights=[r+s*count/total for r,s in zip(self.rates,self.startup)]
        self.sheet=5 if self.mode!='hd' else 3
        self.mux=1+total*.002
        self.verify=2+total*(.009 if self.mode!='hd' else .004)

    def cost(self,frames,count):
        return sum(self.rates)*frames+sum(self.startup)*count

    def setup(self,stage,first,elapsed):
        faces=0 if self.mode=='sphere' else 1+self.total*.012
        scan=(2+self.total*.012) if stage=='scan' else 0
        delay=max(1,(scan if scan else faces)-elapsed)+(faces if scan else 0)
        return dict(progress=0 if scan else 1,batchPercent=0,
                    batchSeconds=round(delay+self.cost(first,1)),
                    totalSeconds=round(delay+self.cost(self.total,self.count)+self.count*self.sheet+self.mux+self.verify))

    def finalize(self,stage,elapsed):
        left={'sheet':self.sheet+self.mux+self.verify,'mux':self.mux+self.verify,'verify':self.verify}
        return dict(progress=98 if stage=='verify' else 96,batchPercent=100,batchSeconds=0,
                    totalSeconds=max(1,round(left[stage]-elapsed)))

    def stage(self,i,a,b,number,fraction,elapsed,finished=False):
        n=b-a
        fraction=max(0,min(1,fraction))
        if finished:
            fraction=1
            net=max(.1*self.rates[i],(elapsed-self.startup[i])/n)
            # A short final batch should not dominate longer batches.
            if n>=80:
                self.recent[i].append(net)
                self.rates[i]=median(self.recent[i][-6:])
        expected=self.startup[i]+self.rates[i]*n
        # Recalculate throughput only on a new frame/tile report. A repeated
        # log line while a large window runs is not a new speed measurement.
        if self.anchor is None or self.anchor[:2]!=(a,i):
            self.anchor=(a,i,0,expected)
        if fraction>self.anchor[2] and not finished:
            observed=max(0,elapsed-self.startup[i])/fraction
            trust=min(.90,fraction*2.5,n*fraction/40)
            forecast=expected+trust*(observed-self.rates[i]*n)
            self.anchor=(a,i,fraction,forecast)
        fraction=self.anchor[2] if not finished else 1
        current=0 if finished else max(1,self.anchor[3]-elapsed,
                                      min(15,expected*.1)*(1-fraction))
        left=current+sum(self.startup[i+1:])+n*sum(self.rates[i+1:])
        future=self.count-number
        total=left+self.cost(self.total-b,future)+(future+1)*self.sheet+self.mux+self.verify
        share=(sum(self.weights[:i])+fraction*self.weights[i])/sum(self.weights)
        return dict(progress=round(2+94*(a+n*share)/self.total,2),
                    batchPercent=100 if finished and i==5 else min(99.9,round(100*share,1)),
                    batchSeconds=math.ceil(left),totalSeconds=math.ceil(total))

def measure(hist,index,frames,seconds):
    if frames>0 and seconds>0:
        hist[index].append(seconds/frames)
        del hist[index][:-8]

def estimate(hist,index,start,end,total,fraction,elapsed):
    length=end-start
    fraction=max(0,min(1,fraction))
    done=(sum(WEIGHTS[:index])+fraction*WEIGHTS[index])/sum(WEIGHTS)
    batch=round(100*done,1)
    overall=round(2+94*(start+length*done)/total,2)
    rates=[median(samples) if samples else fallback for samples,fallback in zip(hist,WEIGHTS)]
    # Use the current stage's observed speed only after some frames have run.
    current=rates[index]*length
    if fraction>=.08 and elapsed>2:
        current=.25*current+.75*elapsed/fraction
    remaining=current*(1-fraction)+length*sum(rates[index+1:])
    # Until the first measurements arrive the relative weights still give
    # progress, but an absolute finish time would be especially speculative.
    ready=any(hist) or (elapsed>=10 and fraction>=.08)
    # Allow a small amount of time for joining and decoding the final video.
    return dict(progress=overall,batchPercent=batch,
                batchSeconds=round(remaining) if ready else -1,
                totalSeconds=round(remaining+(total-end)*sum(rates)+total*.004) if ready else -1)

def fraction_from_log(index,lines,start,end,elapsed,hair=False,surround=0):
    for line in reversed(lines):
        if surround and line.startswith('VR180 '):
            if line=='VR180 READY':return surround
            fields=line.split()
            if len(fields)==3 and all(v.isdecimal() for v in fields[1:]) and int(fields[2]):
                return surround*min(1,int(fields[1])/int(fields[2]))
        if hair and index==3:
            if line.startswith('masks ready'):return .85
            match=re.fullmatch(r'HAIR (\d+) (\d+)',line)
            if match and int(match[2]):
                pos=int(match[1])/int(match[2])
                return .75*min(1,pos)+.10*max(0,min(1,pos-1))
        if index==4 and line.startswith('PAINT_WORK '):
            m=re.fullmatch(r'PAINT_WORK (\d+) (\d+)',line)
            if m and int(m[2]):return surround+(1-surround)*int(m[1])/int(m[2])
        m=re.match(r'PROGRESS (\d+)$',line)
        if m:return surround+(1-surround)*int(m[1])/(end-start)
        if index==0:
            m=re.search(r'map ready: \d+\.\.(\d+)',line)
            if m:return (int(m[1])-start)/(end-start)
        if index in (1,5):
            m=re.match(r'(\d+) [A-Za-z]{3} ',line)
            if m:return int(m[1])/(end-start)
        if index==3:
            m=re.search(r'\[(\d+), ',line)
            if m:
                pos=int(m[1])/(end-start)
                return .85+.15*pos if hair else pos
        if index==4:
            m=re.match(r'[\d.]+ \d+ (\d+) .* pairs ',line)
            if m:return surround+(1-surround)*int(m[1])/(end-start)
    # The original alignment worker emits no intermediate frame counts.
    return min(.9,elapsed/(WEIGHTS[index]*(end-start))) if index==2 else 0

def external(root):
    """Read the independent V9 Fast job without acquiring its lock or writing files."""
    hist=[[] for _ in STAGES]
    ranges={}
    current=None
    for line in (root/'render.log').read_text(encoding='utf8',errors='replace').splitlines():
        m=re.match(r'(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [AP]M) Batch (\d+)/(\d+) +\| +([\d,]+) of ([\d,]+) frames saved .*?\) (.+?) +\| +frames [\d,]+ to ([\d,]+)$',line)
        if m:
            timecode,i,count,a,n,name,last=m.groups()
            a,n,b=[int(x.replace(',','')) for x in (a,n,last)]
            ranges[i]=b+1-a
            current=(timecode,i,count,a,b+1,n,name)
        elif line.startswith('STAGE '):
            _,num,script,duration=line.split()
            if num in ranges and script in LEGACY:
                measure(hist,LEGACY.index(script),ranges[num],float(duration))
    if current is None:return {}
    timecode,i,count,a,b,n,name=current
    script={'Depth tracking':0,'Foreground and background separation':1,'Camera alignment':2,
            'Recovering background from neighboring frames':3,'ProPainter full-frame reconstruction':4,
            'Stereo rendering and encoding':5}[name]
    elapsed=max(0,datetime.now().timestamp()-datetime.strptime(timecode,'%Y-%m-%d %I:%M:%S %p').timestamp())
    path=root/f'{int(i):02}-{LEGACY[script]}.log'
    lines=[]
    if path.exists():
        with path.open('rb') as f:
            f.seek(max(0,path.stat().st_size-4096))
            lines=f.read().decode('utf8','replace').splitlines()
    frac=fraction_from_log(script,lines,a,b,elapsed)
    return dict(batch=i+'/'+count,stageTitle=name,**estimate(hist,script,a,b,n,frac,elapsed))
