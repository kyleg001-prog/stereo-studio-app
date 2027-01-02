"""Run a fixed sequence of worker processes with resumable shot batches."""
import time,os,sys,subprocess,hashlib,json,shutil,uuid,ctypes,re
from pathlib import Path
from .runtime_check import command,environment
from .engine.output_format import output_format,canvas
from .progress import STAGES,Forecast,fraction_from_log,measure

def save(file,obj):
    p=file.with_suffix('.tmp')
    p.write_text(json.dumps(obj))
    p.replace(file)

def batches(edges,target=2750,maximum=3500):
    a=0
    for left,right in zip(edges,edges[1:]):
        if left>a and right-a>maximum:
            yield a,left
            a=left
        if right-a>=target:
            yield a,right
            a=right
    if a<edges[-1]:yield a,edges[-1]

def cleanup(root):
    scratch=root/'scratch'
    if scratch.resolve()!=root.resolve()/'scratch' or not re.fullmatch('[a-f0-9]{24}',root.name):
        raise RuntimeError('Unrecognized scratch folder.')
    for p in scratch.iterdir():
        if p.name in ('hair.tmp','hair.npz','hair.done','surround.npy','radial.npy','radial-range.npy'):
            p.unlink()
            continue
        if re.fullmatch(r'(?:(?:rgb|hdr|alpha|holes|gray|avoid|exact|refined|map-\d+|pending)\.npy|found-\d+\.npz|motion\.npz|encoded\.(?:mkv|mvc|264|hevc)|stereo\.jpg|multi\.cfg|coverage\.csv|state\.json)',p.name):
            p.unlink()

SETUP_STAGES=('scan','faces')
BATCH_STAGES=STAGES

class Runner:
    def __init__(self,base,settings,dest,label,interrupt,progress,output_name=None):
        self.cfg=settings
        self.base=base
        self.interrupt=interrupt
        self.progress=progress
        key=hashlib.sha256(json.dumps([2,self.cfg],sort_keys=True).encode()).hexdigest()[:24]
        self.job=self.base/'stereo_jobs'/key
        source=Path(self.cfg['path'])
        tag='Full' if not self.cfg['length'] else f"{self.cfg['start']}s + {self.cfg['length']}s"
        fmt=output_format(self.cfg)
        self.canvas=canvas(settings)
        if self.canvas.fast:tag+=' - Native 4K Fast'
        elif self.canvas.scale==2:tag+=' - Native 4K'
        elif fmt.separate:tag+=' - '+self.cfg['resolution'].split('-')[0]
        elif (fmt.width,fmt.height)==(3840,2160):tag+=' - 4K'
        elif self.cfg.get('resolution','1080p')!='1080p':tag+=' - 1080p'
        self.fmt=fmt
        self.ai_edges=fmt.vr180 and settings.get('vr_edge',0)==2
        layout=fmt.layout.replace(' ','_') if fmt.vr else fmt.layout
        self.out=dest/(output_name or (source.stem+' - '+label+' - '+tag+' - '+key[:7]+' '+layout+'.'+fmt.container))
        self.prefix=''
        self.frame_hint=0
    def update_batch(self,stats):
        self.progress(stats['progress'])
    def tick(self,step,a,b,lines=(),finished=False):
        elapsed=time.monotonic()-self.started
        if step in SETUP_STAGES:
            if self.prefix:self.update_batch(self.forecast.setup(step,self.first_batch,elapsed))
            return
        if step in ('mux','verify') or (step=='sheet' and b==self.total):
            self.update_batch(self.forecast.finalize(step,elapsed))
            return
        if step not in STAGES:return
        index=STAGES.index(step)
        assisted=step=='recover' and self.cfg.get('hair_assist')
        weight=(.05 if self.canvas.tiled else .35) if step=='paint' and self.ai_edges else 0
        frac=1 if finished else fraction_from_log(index,lines,a,b,elapsed,assisted,weight)
        if finished:
            measure(self.timings,index,b-a,elapsed)
            save(self.job/'timings.json',self.timings)
        stats=self.forecast.stage(index,a,b,self.batch_number,frac,elapsed,finished)
        self.update_batch(stats)
    def launch(self,step,a,b):
        self.interrupt()
        self.started=time.monotonic()
        self.tick(step,a,b)
        log=self.job/'render.log'
        env=environment(self.base)
        env.update(V9_JOB=str(self.job),V9_RANGE=f'{a},{b}')
        print('[V9]',self.prefix,step,flush=True)
        with log.open('ab') as h:
            h.write(f'\n{time.ctime()} {step} {a}–{b}\n'.encode())
            h.flush()
            first=h.tell()
            with subprocess.Popen(command(self.base,'step.py',step),env=env,cwd=self.base,stdout=h,
                                  stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW) as p:
                while p.poll() is None:
                    try:p.wait(timeout=4)
                    except subprocess.TimeoutExpired:
                        with log.open('rb') as f:
                            f.seek(max(first,log.stat().st_size-4096))
                            tail=f.read().decode('utf8','replace').strip().splitlines()
                            self.tick(step,a,b,tail)
                            if tail:print('[V9]',self.prefix,step,tail[-1][:128],flush=True)
                if p.returncode:
                    with log.open('rb') as f:
                        f.seek(max(0,log.stat().st_size-800))
                        raise RuntimeError(f'{step} failed. {log}\n'+f.read().decode('utf8','replace'))
    def run(self):
        import msvcrt
        lock=self.base/'v9full'/'job.lock'
        lock.parent.mkdir(exist_ok=True)
        with lock.open('a+b') as h:
            h.seek(0)
            try:msvcrt.locking(h.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:raise RuntimeError('Another V9 render is running. Wait for it to finish.')
            awake=ctypes.windll.kernel32.SetThreadExecutionState
            awake(0x80000001)
            try:return self.process()
            finally:awake(0x80000000)
    def process(self):
        if self.out.exists():raise FileExistsError(f'Choose another output filename or folder. Already saved at {self.out}')
        root=self.job
        root.mkdir(exist_ok=True,parents=True)
        if root.resolve()!=self.base/'stereo_jobs'/root.name:raise ValueError('Unexpected work folder.')
        temp=root/'scratch'
        temp.mkdir(exist_ok=True)
        if temp.resolve()!=root/'scratch':raise ValueError('Invalid scratch directory.')
        save(root/'request.json',self.cfg)
        manifest=root/'source.json'
        self.forecast=Forecast(self.cfg,root,lambda edges:batches(edges,*self.canvas.batch_limits))
        if not manifest.exists() and self.frame_hint:
            target,maximum=self.canvas.batch_limits
            count=1 if self.frame_hint<=maximum else (self.frame_hint+target-1)//target
            self.forecast.plan(self.frame_hint,count)
            self.first_batch=min(target,self.frame_hint) if count>1 else self.frame_hint
            self.prefix='1'
        if not manifest.exists():self.launch(SETUP_STAGES[0],0,0)
        data=json.loads(manifest.read_text())
        edges=data['edges']
        n=edges[-1]
        self.total=n
        history=root/'timings.json'
        self.timings=json.loads(history.read_text()) if history.exists() else [[] for _ in STAGES]
        runs=list(batches(edges,*self.canvas.batch_limits))
        self.forecast.plan(n,len(runs))
        self.first_batch=runs[0][1]
        self.prefix=f'1/{len(runs)}'
        if not self.fmt.vr360 and any(not (root/f'boxes-{x}.json').exists() for x in edges[:-1]):
            self.launch(SETUP_STAGES[1],0,n)
        self.progress(2)
        parts=[]
        marker=temp/'state.json'
        for i,(a,b) in enumerate(runs):
            self.batch_number=i+1
            self.prefix=f'{i+1}/{len(runs)}'
            self.interrupt()
            part=root/f'part-{a:08}-{b:08}{self.fmt.part_suffix}'
            parts.append(part)
            if part.exists():
                self.progress(2+94*b/n)
                continue
            state=json.loads(marker.read_text()) if marker.exists() else []
            completed=state[2] if state[:2]==[a,b] else 0
            if not completed:
                cleanup(root)
                need=self.canvas.space(b-a)
                if self.ai_edges:need+=640*384*3*(b-a)
                if self.cfg.get('v10_depth'):
                    need+=896*504*4*(b-a)
                if self.cfg.get('preserve_hdr'):
                    h,w=self.canvas.size
                    need+=h*w*6*(b-a)
                if shutil.disk_usage(root).free<need:raise OSError(f'Need {need/2**30:.1f} GiB free on {root.drive}. Resume with the same settings.')
            stages=('depth','encode') if self.fmt.vr360 else BATCH_STAGES
            for j,step in enumerate(stages):
                if j<completed:continue
                self.launch(step,a,b)
                save(marker,[a,b,j+1])
                self.tick(step,a,b,finished=True)
            if not self.fmt.vr360:self.launch('sheet',a,b)
            if self.fmt.layout=='MVC':
                # The .264 rename commits the pair. A retry after moving the
                # dependent view can still publish the saved base view.
                if (temp/'encoded.mvc').exists():(temp/'encoded.mvc').replace(part.with_suffix('.mvc'))
                if not part.with_suffix('.mvc').exists():raise ValueError('Missing MVC dependent view')
            (temp/('encoded'+self.fmt.part_suffix)).rename(part)
            if hasattr(self,'published'):self.published(part,a,b)
            cleanup(root)
        self.prefix=f'{len(runs)}/{len(runs)}'
        self.interrupt()
        files=parts+[p.with_suffix('.mvc') for p in parts if self.fmt.layout=='MVC']
        if shutil.disk_usage(self.out.parent).free<sum(p.stat().st_size for p in files)+2*2**30:
            raise OSError('Insufficient space for final video. Select a different destination and resume.')
        tmp=self.out.parent/('.v9-'+uuid.uuid4().hex+'.partial'+self.out.suffix)
        save(root/'join.json',dict(batches=runs,partial=str(tmp),title=self.out.stem))
        try:
            self.launch('mux',0,n)
            self.progress(98)
            self.launch('verify',0,n)
            tmp.rename(self.out)
        finally:
            if tmp.is_file():tmp.unlink()
        for p in files:
            try:p.unlink()
            except OSError:pass
        self.progress(100)
        print('[V9] Verified',self.out,flush=True)
        return self.out,root/'stages.png'
