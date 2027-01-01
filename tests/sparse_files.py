"""Stand-in model files: the declared size, without using that much disk.

truncate() is not enough on Windows: it writes real zeros, and a full test run then left tens of
gigabytes in the temporary folder.
"""

import os


def sparse_file(path, size, header=b""):
    with open(path, "wb") as handle:
        if os.name == "nt":
            _mark_sparse(handle)
        handle.write(header)
        if size > len(header):
            handle.seek(size - 1)  # writing past the end leaves a hole; truncate() would fill it
            handle.write(b"\0")


def _mark_sparse(handle):
    import ctypes
    import msvcrt
    from ctypes import wintypes

    control = ctypes.WinDLL("kernel32", use_last_error=True).DeviceIoControl
    control.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID,
                        wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    returned = wintypes.DWORD()
    control(msvcrt.get_osfhandle(handle.fileno()), 0x900C4, None, 0, None, 0, ctypes.byref(returned), None)
    # A file system without sparse files (FAT32) says no; the file is then simply written in full.


def bytes_on_disk(path):
    if os.name != "nt":
        return os.stat(path).st_blocks * 512
    import ctypes
    from ctypes import wintypes

    size = ctypes.WinDLL("kernel32", use_last_error=True).GetCompressedFileSizeW
    size.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    size.restype = wintypes.DWORD
    high = wintypes.DWORD()
    low = size(str(path), ctypes.byref(high))
    return (high.value << 32) + low
