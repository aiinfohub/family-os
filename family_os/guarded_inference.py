"""Bounded Ollama calls for explicit application inference, with scoped ownership.

A pre-existing selected model may be reused but is never unloaded by this wrapper.
A request that starts its own model verifies release on every exit path.
"""
import multiprocessing as mp
import math
import subprocess
import time
from contextlib import contextmanager
from .providers import LocalChatProvider,ProviderError
from scripts.model_resources import resident_models,unload_model


def sample_gpu():
    try:
        output=subprocess.check_output(['nvidia-smi','--query-gpu=temperature.gpu,memory.used,memory.free','--format=csv,noheader,nounits'],text=True,timeout=5)
        temp,used,free=[float(v.strip()) for v in output.splitlines()[0].split(',')]
        return {'temperature_c':temp,'used_mib':int(used),'free_mib':int(free)}
    except (OSError,ValueError,IndexError,subprocess.SubprocessError) as error:
        raise ProviderError('Cannot verify GPU temperature and memory; inference was stopped.') from error


def verify_sample(sample, minimum_free=1024):
    if not all(math.isfinite(sample[key]) for key in ('temperature_c','free_mib')):
        raise ProviderError('Invalid GPU telemetry; inference was stopped.')
    if sample['temperature_c']>=80:raise ProviderError('GPU reached the 80 C inference stop threshold.')
    if sample['free_mib']<minimum_free:raise ProviderError('Insufficient free VRAM for local inference.')


def _worker(connection,config,kwargs):
    try:
        provider=LocalChatProvider(**config)
        value=provider.complete(**kwargs)
        connection.send({'value':value,'metrics':provider.last_metrics})
    except Exception as error:connection.send({'error':str(error)})
    finally:connection.close()


class GuardedLocalProvider:
    def __init__(self,provider):
        self.provider=provider
        self.last_resources={}
        self.last_metrics={}
        self.last_session={}
        self._session=None
        # Optional application lock released while waiting for the model, so
        # the site keeps answering. The caller must serialize model requests.
        self.release_lock=None

    @contextmanager
    def session(self):
        """One model load for several calls: an owned load is released at the end."""
        if self._session is not None:
            yield
            return
        self._session={'calls':0,'loads':0,'owned':False}
        started=time.monotonic()
        try:
            yield
        finally:
            stats,self._session=self._session,None
            stats['unloaded']=False
            if stats.pop('owned'):
                # The note is already saved; report an unverified release instead of failing the save.
                try:
                    unload_model(self.provider.base_url,self.provider.model)
                    stats['unloaded']=True
                except Exception as error:stats['release_error']=str(error)
            stats['duration_seconds']=round(time.monotonic()-started,3)
            self.last_session=stats

    @contextmanager
    def _released(self):
        lock,released=self.release_lock,False
        if lock is not None:
            try:lock.release();released=True
            except RuntimeError:pass  # not held by this thread (direct calls)
        try:
            yield
        finally:
            if released:lock.acquire()

    @property
    def name(self):
        return self.provider.name

    @property
    def model(self):
        return self.provider.model

    def complete(self,**kwargs):
        provider=self.provider
        if provider is None:raise ProviderError('No local model is configured; enter items manually.')
        if provider.kind!='ollama':raise ProviderError('Guarded local inference currently supports Ollama only.')
        if provider.preflight:provider.preflight()
        with self._released():
            return self._run(kwargs)

    def _run(self,kwargs):
        call_started=time.monotonic()
        provider=self.provider
        session=self._session
        if session is not None:session['calls']+=1
        try:residents=resident_models(provider.base_url)
        except Exception as error:raise ProviderError('Cannot verify model residency.') from error
        selected=[r for r in residents if r.get('name')==provider.model or r.get('model')==provider.model]
        if len(residents)>len(selected):raise ProviderError('Another model is resident. Leave its workload intact and retry when it is free.')
        owns_load=not selected
        before=sample_gpu()
        available=before['free_mib']+sum(r.get('size_vram',0) for r in selected)/1048576
        verify_sample(before)
        if available<22528:raise ProviderError('Local inference needs at least 22 GiB available to this model.')
        context=mp.get_context('spawn')
        receiver,sender=context.Pipe(duplex=False)
        config={'kind':provider.kind,'model':provider.model,'base_url':provider.base_url,'timeout':90}
        process=context.Process(target=_worker,args=(sender,config,kwargs))
        samples=[before]
        started=False
        result=None
        try:
            process.start();started=True;sender.close()
            deadline=time.monotonic()+100
            while not receiver.poll(1):
                sample=sample_gpu();samples.append(sample);verify_sample(sample)
                if time.monotonic()>deadline:raise ProviderError('Local inference exceeded its time limit.')
                if not process.is_alive():
                    # The worker may send/exit between the preceding poll and
                    # is_alive check. Drain that terminal reply before failing.
                    if receiver.poll(.1):break
                    raise ProviderError('Local inference exited without a result.')
            result=receiver.recv()
            sample=sample_gpu();samples.append(sample);verify_sample(sample)
            if 'error' in result:raise ProviderError(result['error'])
            self.last_metrics=result['metrics']
            return result['value']
        except EOFError as error:raise ProviderError('Local model closed unexpectedly.') from error
        finally:
            if started:
                process.join(timeout=1)
                if process.is_alive():process.terminate();process.join(timeout=5)
            receiver.close();sender.close()
            self.last_resources={'before':before,'peak_temperature_c':max(s['temperature_c'] for s in samples),'peak_total_used_mib':max(s['used_mib'] for s in samples),'reused_existing_model':not owns_load,'unloaded':False}
            if owns_load and started and session is not None:
                session['loads']+=1;session['owned']=True
            elif owns_load and started:
                try:
                    unload_model(provider.base_url,provider.model)
                    self.last_resources['unloaded']=True
                except Exception as error:
                    raise ProviderError('Detection ended, but model release could not be verified. Use Release VRAM and check resources.') from error
            self.last_resources['after']=sample_gpu()
            self.last_resources['duration_seconds']=round(time.monotonic()-call_started,3)


# Compatibility for existing photo callers and evaluation fixtures.
GuardedPhotoProvider = GuardedLocalProvider
