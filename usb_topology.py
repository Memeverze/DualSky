"""Non-invasive Windows PnP topology monitoring. Does not open USB devices.

Uses SetupDiGetClassDevsW with DIGCF_PRESENT|DIGCF_ALLCLASSES and the USB
enumerator, then SetupDiEnumDeviceInfo/SetupDiGetDeviceInstanceIdW. This
only queries the OS device information set, rather than calling libusb.
"""
import os


def snapshot():
    if os.name!='nt':
        return None
    import ctypes as c
    from ctypes import wintypes as w

    class GUID(c.Structure):
        _fields_=[('Data1',w.DWORD),('Data2',w.WORD),('Data3',w.WORD),('Data4',c.c_ubyte*8)]
    class DEVINFO(c.Structure):
        _fields_=[('cbSize',w.DWORD),('ClassGuid',GUID),('DevInst',w.DWORD),('Reserved',c.c_size_t)]

    api=c.WinDLL('setupapi',use_last_error=True)
    get=api.SetupDiGetClassDevsW
    get.argtypes=[c.c_void_p,w.LPCWSTR,w.HWND,w.DWORD]
    get.restype=c.c_void_p
    enum=api.SetupDiEnumDeviceInfo
    enum.argtypes=[c.c_void_p,w.DWORD,c.POINTER(DEVINFO)]
    enum.restype=w.BOOL
    ident=api.SetupDiGetDeviceInstanceIdW
    ident.argtypes=[c.c_void_p,c.POINTER(DEVINFO),w.LPWSTR,w.DWORD,c.POINTER(w.DWORD)]
    ident.restype=w.BOOL
    destroy=api.SetupDiDestroyDeviceInfoList
    destroy.argtypes=[c.c_void_p]
    destroy.restype=w.BOOL
    data=get(None,'USB',None,0x02|0x04)  # DIGCF_PRESENT | DIGCF_ALLCLASSES
    if data in (None,c.c_void_p(-1).value):raise c.WinError(c.get_last_error())
    result=set()
    try:
        i=0
        while True:
            info=DEVINFO();info.cbSize=c.sizeof(info)
            if not enum(data,i,c.byref(info)):
                err=c.get_last_error()
                if err==259:break  # ERROR_NO_MORE_ITEMS
                raise c.WinError(err)
            i+=1
            buf=c.create_unicode_buffer(1024)
            if not ident(data,c.byref(info),buf,len(buf),None):
                raise c.WinError(c.get_last_error())
            value=buf.value.upper()
            if value.startswith('USB\\VID_') and '&MI_' not in value.split('\\')[1]:
                result.add(value)
    finally:
        destroy(data)
    return frozenset(result)
