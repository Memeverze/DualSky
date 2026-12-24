"""Terminate child decoders if the Windows manager is forcibly closed."""
import os

class WindowsJob:
    def __init__(self):
        self.handle=None
        if os.name!='nt':
            return
        import ctypes as c
        from ctypes import wintypes as w
        class BasicLimit(c.Structure):
            _fields_=[('PerProcessUserTimeLimit',c.c_longlong),('PerJobUserTimeLimit',c.c_longlong),
                      ('LimitFlags',w.DWORD),('MinimumWorkingSetSize',c.c_size_t),('MaximumWorkingSetSize',c.c_size_t),
                      ('ActiveProcessLimit',w.DWORD),('Affinity',c.c_size_t),('PriorityClass',w.DWORD),('SchedulingClass',w.DWORD)]
        class IOCounters(c.Structure):
            _fields_=[(k,c.c_ulonglong) for k in ('ReadOperationCount','WriteOperationCount','OtherOperationCount','ReadTransferCount','WriteTransferCount','OtherTransferCount')]
        class ExtendedLimit(c.Structure):
            _fields_=[('BasicLimitInformation',BasicLimit),('IoInfo',IOCounters),
                      ('ProcessMemoryLimit',c.c_size_t),('JobMemoryLimit',c.c_size_t),
                      ('PeakProcessMemoryUsed',c.c_size_t),('PeakJobMemoryUsed',c.c_size_t)]
        k=c.WinDLL('kernel32',use_last_error=True)
        k.CreateJobObjectW.argtypes=[c.c_void_p,w.LPCWSTR];k.CreateJobObjectW.restype=w.HANDLE
        k.SetInformationJobObject.argtypes=[w.HANDLE,c.c_int,c.c_void_p,w.DWORD];k.SetInformationJobObject.restype=w.BOOL
        k.AssignProcessToJobObject.argtypes=[w.HANDLE,w.HANDLE];k.AssignProcessToJobObject.restype=w.BOOL
        k.CloseHandle.argtypes=[w.HANDLE];k.CloseHandle.restype=w.BOOL
        handle=k.CreateJobObjectW(None,None)
        if not handle: raise c.WinError(c.get_last_error())
        limits=ExtendedLimit()
        limits.BasicLimitInformation.LimitFlags=0x2000 # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k.SetInformationJobObject(handle,9,c.byref(limits),c.sizeof(limits)):
            err=c.get_last_error();k.CloseHandle(handle);raise c.WinError(err)
        self.handle=handle
        self.k=k
        self.c=c
        self.w=w
    def add(self,proc):
        if self.handle and not self.k.AssignProcessToJobObject(self.handle,self.w.HANDLE(int(proc._handle))):
            raise self.c.WinError(self.c.get_last_error())
    def close(self):
        if self.handle:
            self.k.CloseHandle(self.handle)
            self.handle=None
