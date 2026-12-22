"""Fresh suspended child in a kill-on-close Windows job; no breakaway allowed.

The kernel job owns descendants even if their original parent exits. This helper
does not attach existing processes or set memory/CPU restrictions.
"""
import ctypes
from ctypes import wintypes as w
import subprocess


class BasicLimits(ctypes.Structure):
    _fields_ = [('processTime',ctypes.c_int64),('jobTime',ctypes.c_int64),
                ('flags',w.DWORD),('minimum',ctypes.c_size_t),('maximum',ctypes.c_size_t),
                ('active',w.DWORD),('affinity',ctypes.c_size_t),('priority',w.DWORD),('scheduling',w.DWORD)]


class ExtendedLimits(ctypes.Structure):
    _fields_ = [('basic',BasicLimits),('io',ctypes.c_uint64*6),
                ('processMemory',ctypes.c_size_t),('jobMemory',ctypes.c_size_t),
                ('peakProcess',ctypes.c_size_t),('peakJob',ctypes.c_size_t)]


class Startup(ctypes.Structure):
    _fields_ = [('cb',w.DWORD),('reserved',w.LPWSTR),('desktop',w.LPWSTR),('title',w.LPWSTR),
                ('x',w.DWORD),('y',w.DWORD),('width',w.DWORD),('height',w.DWORD),
                ('charsX',w.DWORD),('charsY',w.DWORD),('fill',w.DWORD),('flags',w.DWORD),
                ('show',w.WORD),('reservedSize',w.WORD),('reservedBytes',ctypes.c_void_p),
                ('stdin',w.HANDLE),('stdout',w.HANDLE),('stderr',w.HANDLE)]


class ProcessInfo(ctypes.Structure):
    _fields_ = [('process',w.HANDLE),('thread',w.HANDLE),('pid',w.DWORD),('tid',w.DWORD)]


class OwnedJob:
    def __init__(self,args,cwd):
        self.api=ctypes.WinDLL('kernel32',use_last_error=True)
        signatures={
            'CreateJobObjectW':([ctypes.c_void_p,w.LPCWSTR],w.HANDLE),
            'SetInformationJobObject':([w.HANDLE,ctypes.c_int,ctypes.c_void_p,w.DWORD],w.BOOL),
            'CreateProcessW':([w.LPCWSTR,w.LPWSTR,ctypes.c_void_p,ctypes.c_void_p,w.BOOL,w.DWORD,ctypes.c_void_p,w.LPCWSTR,ctypes.POINTER(Startup),ctypes.POINTER(ProcessInfo)],w.BOOL),
            'AssignProcessToJobObject':([w.HANDLE,w.HANDLE],w.BOOL),
            'ResumeThread':([w.HANDLE],w.DWORD),
            'QueryInformationJobObject':([w.HANDLE,ctypes.c_int,ctypes.c_void_p,w.DWORD,ctypes.POINTER(w.DWORD)],w.BOOL),
            'TerminateJobObject':([w.HANDLE,w.UINT],w.BOOL),
            'TerminateProcess':([w.HANDLE,w.UINT],w.BOOL),
            'GetExitCodeProcess':([w.HANDLE,ctypes.POINTER(w.DWORD)],w.BOOL),
            'CloseHandle':([w.HANDLE],w.BOOL),
        }
        for name,(argspec,result) in signatures.items():
            function=getattr(self.api,name)
            function.argtypes=argspec
            function.restype=result
        self.job=self.api.CreateJobObjectW(None,None)
        self.process=None
        self.pid=None
        if not self.job:raise ctypes.WinError(ctypes.get_last_error())
        info=ProcessInfo()
        try:
            limits=ExtendedLimits()
            limits.basic.flags=0x2000 # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not self.api.SetInformationJobObject(self.job,9,ctypes.byref(limits),ctypes.sizeof(limits)):
                raise ctypes.WinError(ctypes.get_last_error())
            startup=Startup()
            startup.cb=ctypes.sizeof(startup)
            command=ctypes.create_unicode_buffer(subprocess.list2cmdline([str(a) for a in args]))
            if not self.api.CreateProcessW(str(args[0]),command,None,None,False,0x4|0x08000000,None,str(cwd),ctypes.byref(startup),ctypes.byref(info)):
                raise ctypes.WinError(ctypes.get_last_error())
            self.process=info.process
            self.pid=info.pid
            if not self.api.AssignProcessToJobObject(self.job,self.process):
                raise ctypes.WinError(ctypes.get_last_error())
            if self.api.ResumeThread(info.thread)==0xFFFFFFFF:
                raise ctypes.WinError(ctypes.get_last_error())
        except BaseException:
            if info.process:self.api.TerminateProcess(info.process,137)
            self.close()
            raise
        finally:
            if info.thread:self.api.CloseHandle(info.thread)

    def pids(self):
        capacity=64
        while capacity<=4096:
            buffer=ctypes.create_string_buffer(8+ctypes.sizeof(ctypes.c_size_t)*capacity)
            used=w.DWORD()
            okay=self.api.QueryInformationJobObject(self.job,3,buffer,len(buffer),ctypes.byref(used))
            if not okay:
                if ctypes.get_last_error()==234:
                    capacity*=2
                    continue
                raise ctypes.WinError(ctypes.get_last_error())
            assigned,count=(w.DWORD*2).from_buffer(buffer)
            if assigned>count:
                capacity*=2
                continue
            return list((ctypes.c_size_t*count).from_buffer(buffer,8))
        raise RuntimeError('Owned job exceeded bounded PID capacity')

    def poll(self):
        value=w.DWORD()
        if not self.api.GetExitCodeProcess(self.process,ctypes.byref(value)):
            raise ctypes.WinError(ctypes.get_last_error())
        return None if value.value==259 else value.value

    def terminate_all(self):
        if not self.api.TerminateJobObject(self.job,137):
            raise ctypes.WinError(ctypes.get_last_error())

    def close(self):
        if self.job:
            self.api.CloseHandle(self.job)
            self.job=None
        if self.process:
            self.api.CloseHandle(self.process)
            self.process=None
